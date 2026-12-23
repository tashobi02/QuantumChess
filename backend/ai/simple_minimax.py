"""Deterministic baseline minimax controller with strict branch caps."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Optional

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.evaluation import PIECE_VALUES, king_threat_from_actions, opponent_color
from backend.ai.models import ActionKind, AgentIdentity, BotAction, BotDecision, Color
from backend.ai.outcomes import _BranchNeeded, _PrefixOutcomeSampler, exact_action_outcomes
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.quantum.geometry import is_sliding_piece, is_valid_geometry, squares_between
from backend.quantum.models import QuantumPiece
from backend.state import PieceType, Position

FIXED_SEARCH_DEPTH = 2
MAX_TOTAL_BRANCHES = 20
MAX_BRANCH_PER_PIECE = 3
DEFAULT_MOVE_TIME_LIMIT_MS = 500
SOFT_TIMEOUT_FRACTION = 0.7

_WIN_SCORE = 100000.0
_LOSS_SCORE = -100000.0
_NEG_INF = float("-inf")
_POS_INF = float("inf")
_PROB_EPS = 1e-12
MAX_STOCHASTIC_OUTCOMES = 24
CLASSICAL_MAX_OUTCOMES = 2   # dual-branch cap: at most 2 outcomes in CLASSICAL_MODE

# Per-type action caps for the top-level candidate selection.
# MAX_REGULAR + MAX_SPLIT + MAX_MERGE must not exceed MAX_ACTIONS.
MAX_ACTIONS = 20  # kept for opponent inner-loop and diagnostics
MAX_REGULAR = 12
MAX_SPLIT   = 4
MAX_MERGE   = 4

# Blending weights for the combined move score.
# EV_WEIGHT controls how much long-term expected value matters vs the
# worst-case branch outcome (short-term safety).  0.7/0.3 means the bot
# optimises primarily for EV but won't ignore high-variance risks.
EV_WEIGHT = 0.7

# Quantum superposition bonus added to evaluate_classical per extra branch a
# piece occupies.  A piece with N branches receives (N-1) × QUANTUM_BONUS_PER_BRANCH.
# Calibrated well below a pawn value (pawn = 10.0 in score units) so it can
# never override a material advantage — it only breaks ties in equal positions.
QUANTUM_BONUS_PER_BRANCH = 0.3

# Blunder prevention: any evaluated action scoring below (best − BLUNDER_THRESHOLD)
# is considered unsafe and excluded from all post-minimax override mechanisms.
BLUNDER_THRESHOLD = 5.0

# Trade filter: block a capture where the mover loses ≥ TRADE_FILTER_THRESHOLD
# more than it gains, unless the minimax already justifies it via score.
TRADE_FILTER_THRESHOLD = 2.0  # any piece taking a piece worth ≥2 less is flagged

# Root-level tactical filter applied as the final override after all minimax logic.
TACTICAL_CHECK_TOP_N    = 5    # number of top minimax actions to probe (1-ply)
TACTICAL_LOSS_THRESHOLD = 2.0  # reject a move if opponent can gain this many pawn-units

_SIMULATION_DEBUG = False  # assert simulation does not mutate the input engine
_EV_DEBUG = False          # print per-action EV and probability-sum traces
_EVAL_DEBUG = False        # print evaluation breakdowns at leaf nodes
_RUNTIME_DEBUG = False     # trace bot identity, version, and final move at runtime
_ACTIONS_DEBUG = False     # print per-type action counts before each search

# Bump this tag whenever the algorithm changes — allows the runtime log to confirm
# which exact version of the logic is executing.
_VERSION_TAG = "simplemnmx_v2_ev+worstcase_blend"

CLASSICAL_MODE = False     # dual-branch sampling: up to 2 outcomes, capture branch always included

_CORE_CENTER = {
    "d4", "e4", "d5", "e5",
}
_INNER_RING_CENTER = {
    "c3", "d3", "e3", "f3",
    "c4", "f4",
    "c5", "f5",
    "c6", "d6", "e6", "f6",
}


class _GreedySampler:
    """Legacy single-outcome sampler — superseded by dual-branch in CLASSICAL_MODE.

    Kept for reference.  Always picks the most-probable branch (probability >= 0.5).
    No longer used by _simulate_outcomes; see the CLASSICAL_MODE dual-branch path.
    """

    def bernoulli(self, probability: float) -> bool:
        return probability >= 0.5


def _extra_branch_count(board: QuantumBoard) -> int:
    return sum(
        len(piece.branches) - 1
        for piece in board.pieces.values()
        if not piece.is_eliminated()
    )


def _renormalize_piece(piece: QuantumPiece) -> None:
    if piece.is_eliminated():
        return
    total = sum(piece.branches.values())
    if total <= 0.0:
        piece.branches = {}
        return
    piece.branches = {
        square: probability / total
        for square, probability in piece.branches.items()
    }


def _prune_piece_branch_limit(board: QuantumBoard) -> None:
    for piece in sorted(board.pieces.values(), key=lambda item: item.piece_id):
        if len(piece.branches) <= MAX_BRANCH_PER_PIECE:
            continue
        ordered = sorted(
            piece.branches.items(),
            key=lambda item: (item[1], item[0].to_algebraic()),
        )
        keep = ordered[-MAX_BRANCH_PER_PIECE:]
        piece.branches = {square: probability for square, probability in keep}
        _renormalize_piece(piece)


def _next_global_prune_candidate(
    board: QuantumBoard,
) -> tuple[QuantumPiece, Position] | None:
    candidates: list[tuple[float, str, str, QuantumPiece, Position]] = []
    for piece in board.pieces.values():
        if len(piece.branches) <= 1:
            continue
        for square, probability in piece.branches.items():
            candidates.append(
                (
                    probability,
                    piece.piece_id,
                    square.to_algebraic(),
                    piece,
                    square,
                )
            )
    if not candidates:
        return None

    _, _, _, piece, square = min(candidates, key=lambda item: (item[0], item[1], item[2]))
    return piece, square


def enforce_branch_limits(engine: QuantumChessEngine) -> None:
    """Enforce strict branch caps by pruning least-probable extra branches."""
    board = engine.board

    _prune_piece_branch_limit(board)

    while _extra_branch_count(board) > MAX_TOTAL_BRANCHES:
        candidate = _next_global_prune_candidate(board)
        if candidate is None:
            break
        piece, square = candidate
        piece.remove_square(square)
        _renormalize_piece(piece)

    engine.entanglement.prune_stale_rules()


def _filter_actions_for_minimax(
    actions: list[BotAction],
    *,
    preserve_order: bool = False,
) -> list[BotAction]:
    regular_actions = [action for action in actions if action.action_kind == ActionKind.REGULAR]
    if len(regular_actions) <= MAX_ACTIONS:
        return regular_actions

    captures = [action for action in regular_actions if action.is_capture]
    quiet = [action for action in regular_actions if not action.is_capture]
    if preserve_order:
        return (captures + quiet)[:MAX_ACTIONS]

    captures.sort(key=lambda action: action.short_label())
    quiet.sort(key=lambda action: action.short_label())
    return (captures + quiet)[:MAX_ACTIONS]


def _likely_king_square(board: QuantumBoard, color: Color) -> Optional[Position]:
    king_branches: list[tuple[float, str, Position]] = []
    for piece in board.pieces.values():
        if piece.color != color or piece.piece_type != PieceType.KING or piece.is_eliminated():
            continue
        for square, probability in piece.branches.items():
            king_branches.append((probability, square.to_algebraic(), square))

    if not king_branches:
        return None
    _, _, square = max(king_branches, key=lambda item: (item[0], item[1]))
    return square


def _adjacent(square_a: Position, square_b: Position) -> bool:
    return max(abs(square_a.row - square_b.row), abs(square_a.col - square_b.col)) == 1


def _capture_square(engine: QuantumChessEngine, action: BotAction) -> Position:
    en_passant = engine.board.en_passant
    if en_passant.target_square == action.target and en_passant.capture_square is not None:
        return en_passant.capture_square
    return action.target


def _action_ordering_score(
    engine: QuantumChessEngine,
    action: BotAction,
    *,
    mobility_by_piece: dict[str, int],
    own_king_square: Optional[Position],
) -> float:
    score = 0.0

    if action.is_capture:
        score += 10.0

    piece = engine.board.get_piece(action.piece_id)
    if piece is not None:
        if piece.piece_type == PieceType.KING:
            if action.target.to_algebraic() in {"g1", "c1", "g8", "c8"}:
                score += 5.0
            else:
                source_center = abs(action.source.row - 3.5) + abs(action.source.col - 3.5)
                target_center = abs(action.target.row - 3.5) + abs(action.target.col - 3.5)
                if target_center > source_center:
                    score += 5.0
        elif own_king_square is not None:
            if _adjacent(action.target, own_king_square) and not _adjacent(action.source, own_king_square):
                score += 5.0

    if action.is_capture:
        defender_square = _capture_square(engine, action)
        threatened_pieces = [
            piece.piece_id
            for piece, probability in engine.board.pieces_at(defender_square)
            if piece.color != engine.board.turn and probability > _PROB_EPS
        ]
        if any(mobility_by_piece.get(piece_id, 0) > 0 for piece_id in threatened_pieces):
            score += 3.0

    if (
        piece is not None
        and not action.is_capture
        and piece.piece_type in {PieceType.BISHOP, PieceType.ROOK, PieceType.QUEEN}
    ):
        has_path_blocker = False
        for square in squares_between(action.source, action.target):
            for occupant, probability in engine.board.pieces_at(square):
                if occupant.piece_id == action.piece_id or probability <= _PROB_EPS:
                    continue
                has_path_blocker = True
                break
            if has_path_blocker:
                break
        if has_path_blocker:
            score -= 2.0

    target_algebraic = action.target.to_algebraic()
    if target_algebraic in _CORE_CENTER:
        score += 0.75
    elif target_algebraic in _INNER_RING_CENTER:
        score += 0.35

    return score


def order_actions(engine: QuantumChessEngine, actions: list[BotAction]) -> list[BotAction]:
    actor = engine.board.turn
    opponent = opponent_color(actor)
    opponent_actions = enumerate_legal_actions(engine, color=opponent)
    mobility_by_piece: dict[str, int] = {}
    for action in opponent_actions:
        mobility_by_piece[action.piece_id] = mobility_by_piece.get(action.piece_id, 0) + 1

    own_king_square = _likely_king_square(engine.board, actor)
    scored_actions = [
        (
            _action_ordering_score(
                engine,
                action,
                mobility_by_piece=mobility_by_piece,
                own_king_square=own_king_square,
            ),
            action,
        )
        for action in actions
    ]
    scored_actions.sort(key=lambda item: (-item[0], item[1].short_label()))
    return [action for _, action in scored_actions]


def _fallback_center_score(square: Position) -> float:
    algebraic = square.to_algebraic()
    if algebraic in _CORE_CENTER:
        return 2.0
    if algebraic in _INNER_RING_CENTER:
        return 1.0
    return 0.0


def _select_fallback_action(actions: list[BotAction]) -> BotAction:
    for action in actions:
        if action.is_capture:
            return action

    best_center_action: Optional[BotAction] = None
    best_center_score = 0.0
    for action in actions:
        center_score = _fallback_center_score(action.target)
        if center_score > best_center_score:
            best_center_score = center_score
            best_center_action = action

    if best_center_action is not None:
        return best_center_action
    return actions[0]


def _quantum_action_priority(engine: QuantumChessEngine, action: BotAction) -> float:
    """Ordering score for split and merge actions.

    Prefers high-value pieces (so a queen-split is tried before a pawn-split)
    with a small bonus for placing a branch on a central square.
    """
    piece = engine.board.get_piece(action.piece_id)
    piece_value = PIECE_VALUES[piece.piece_type] if piece is not None else 0.0
    target_alg = action.target.to_algebraic()
    center_bonus = (
        0.75 if target_alg in _CORE_CENTER
        else 0.35 if target_alg in _INNER_RING_CENTER
        else 0.0
    )
    return piece_value + center_bonus


def _select_candidate_actions(
    engine: QuantumChessEngine,
    legal_actions: list[BotAction],
) -> list[BotAction]:
    """Partition, order, and cap all action types for the top-level minimax search.

    Returns at most MAX_REGULAR regular moves, MAX_SPLIT split moves, and
    MAX_MERGE merge moves (total ≤ MAX_REGULAR + MAX_SPLIT + MAX_MERGE = 20).
    All three types are passed as-is to the minimax loop, which treats them
    identically through _simulate_outcomes.
    """
    regular = [a for a in legal_actions if a.action_kind == ActionKind.REGULAR]
    split   = [a for a in legal_actions if a.action_kind == ActionKind.SPLIT]
    merge   = [a for a in legal_actions if a.action_kind == ActionKind.MERGE]

    # Regular: existing ordering (captures first, then centre, path-clear heuristic)
    ordered_regular = order_actions(engine, regular)
    selected_regular = ordered_regular[:MAX_REGULAR]

    # Split/merge: high-value piece first, then centre proximity
    selected_split = sorted(
        split,
        key=lambda a: (-_quantum_action_priority(engine, a), a.short_label()),
    )[:MAX_SPLIT]

    selected_merge = sorted(
        merge,
        key=lambda a: (-_quantum_action_priority(engine, a), a.short_label()),
    )[:MAX_MERGE]

    if _ACTIONS_DEBUG:
        print(
            f"[ACTIONS] regular={len(selected_regular)}"
            f" split={len(selected_split)}"
            f" merge={len(selected_merge)}"
            f" total={len(selected_regular) + len(selected_split) + len(selected_merge)}"
        )

    # Interleave the top split early (after up to 3 captures) so at least one
    # split gets scored even when the time budget cuts the root loop short.
    if selected_split and selected_regular:
        capture_count = sum(1 for a in selected_regular if a.is_capture)
        insert_at = min(len(selected_regular), max(1, min(capture_count, 3)))
        return (
            selected_regular[:insert_at]
            + selected_split[:1]
            + selected_regular[insert_at:]
            + selected_split[1:]
            + selected_merge
        )

    return selected_regular + selected_split + selected_merge


def _build_static_fallback_scores(
    engine: QuantumChessEngine,
    candidate_actions: list[BotAction],
    legal_actions: list[BotAction],
    color: Color,
    opp_legal_now: list[BotAction],
) -> dict[BotAction, float]:
    """Fast static scores for zero-root timeout fallback into _tactical_override."""
    opp = opponent_color(color)
    mobility_by_piece: dict[str, int] = {}
    for opp_action in opp_legal_now:
        mobility_by_piece[opp_action.piece_id] = (
            mobility_by_piece.get(opp_action.piece_id, 0) + 1
        )
    own_king_square = _likely_king_square(engine.board, color)
    promo_row = 0 if color == Color.WHITE else 7

    actions_to_score = list(candidate_actions)
    seen = set(actions_to_score)
    for action in legal_actions:
        if action in seen:
            continue
        piece = engine.board.get_piece(action.piece_id)
        if piece is not None and piece.piece_type == PieceType.KING:
            actions_to_score.append(action)
            seen.add(action)

    scores: dict[BotAction, float] = {}
    for action in actions_to_score:
        if action.action_kind == ActionKind.REGULAR:
            score = _action_ordering_score(
                engine,
                action,
                mobility_by_piece=mobility_by_piece,
                own_king_square=own_king_square,
            )
            if action.is_capture:
                cap_sq = _capture_square(engine, action)
                victim_val = max(
                    (
                        PIECE_VALUES.get(p.piece_type, 0.0) * prob
                        for p, prob in engine.board.pieces_at(cap_sq)
                        if p.color == opp and prob > _PROB_EPS
                    ),
                    default=0.0,
                )
                score += 10.0 * victim_val
            piece = engine.board.get_piece(action.piece_id)
            if (
                piece is not None
                and piece.piece_type == PieceType.PAWN
                and action.target.row == promo_row
            ):
                score += 10.0 * (
                    PIECE_VALUES[PieceType.QUEEN] - PIECE_VALUES[PieceType.PAWN]
                )
        else:
            score = _fallback_center_score(action.target)
        scores[action] = score
    return scores


def _is_bad_trade_capture(
    engine: QuantumChessEngine,
    action: BotAction,
    score: float,
    minimax_best: float,
) -> bool:
    """True when a higher-value piece captures a lower-value piece that is defended.

    Blocks any capture where:
      1. moving_value >= captured_value + TRADE_FILTER_THRESHOLD  (attacker worth more)
      2. score < minimax_best - 0.5                               (minimax sees the loss)

    The near-zero score tolerance (0.5) makes this effectively absolute: a genuinely
    good free capture always scores very close to the minimax best, while capturing a
    defended piece scores much worse once the retake is seen.
    """
    if not action.is_capture:
        return False
    if score >= minimax_best - 0.5:
        return False  # minimax scores this almost as good as best — allow it

    moving = engine.board.get_piece(action.piece_id)
    if moving is None:
        return False
    mv = PIECE_VALUES.get(moving.piece_type, 0.0)

    cap_sq = _capture_square(engine, action)
    opp    = opponent_color(moving.color)
    cv = max(
        (PIECE_VALUES.get(p.piece_type, 0.0) * prob
         for p, prob in engine.board.pieces_at(cap_sq) if p.color == opp),
        default=0.0,
    )
    return mv >= cv + TRADE_FILTER_THRESHOLD


def count_quantum_pieces(engine: QuantumChessEngine, color: Color) -> int:
    """Return the number of non-eliminated pieces of `color` in superposition (>1 branch)."""
    return sum(
        1 for p in engine.board.pieces.values()
        if p.color == color and not p.is_eliminated() and len(p.branches) > 1
    )


# ── Opening book ─────────────────────────────────────────────────────────────
# Each entry is the full bilateral move sequence for one opening variant.
# Classical moves: "e2e4" — four characters, source square then target square.
# Quantum splits:  "split:g1->f3|h3" — piece at g1 spreads to f3 AND h3.
# The controller selects one entry at construction time and follows it until
# the position diverges (move not found in legal_actions) or the list ends.
_OPENING_BOOK: list[list[str]] = [
    # 1. Italian Game — white knight splits at ply 2 (white's 2nd move)
    ["e2e4", "e7e5", "split:g1->f3|h3", "b8c6", "f1c4"],
    # 2. Queen's Gambit — white knight splits at ply 2
    ["d2d4", "d7d5", "split:g1->f3|h3", "g8f6", "c2c4"],
    # 3. Caro-Kann — white knight splits at ply 2
    ["e2e4", "c7c6", "split:g1->f3|h3", "d7d5", "e4e5"],
    # 4. KIA — black knight splits at ply 1 (black's 1st move)
    ["g1f3", "split:g8->f6|h6", "g2g3", "d7d5", "f1g2"],
    # 5. Quantum flagship: white splits immediately at ply 0
    ["split:g1->f3|h3", "e7e5", "g2g3", "d7d5"],
]


def _parse_opening_move_str(
    move_str: str,
    legal_actions: list[BotAction],
) -> Optional[BotAction]:
    """Match one opening-book entry string to a legal BotAction.

    Returns the matching action, or None if the move is not legal in the
    current position (triggering fallback to normal minimax).
    """
    if move_str.startswith("split:"):
        # Format: "split:g1->f3|h3"
        rest = move_str[6:]  # "g1->f3|h3"
        try:
            source_part, targets_part = rest.split("->", 1)
            t1_str, t2_str = targets_part.split("|", 1)
            src = Position.from_algebraic(source_part.strip())
            t1  = Position.from_algebraic(t1_str.strip())
            t2  = Position.from_algebraic(t2_str.strip())
        except (ValueError, IndexError):
            return None
        target_set = frozenset((t1, t2))
        for action in legal_actions:
            if (
                action.action_kind == ActionKind.SPLIT
                and action.source == src
                and frozenset(action.target_squares()) == target_set
            ):
                return action
        return None

    elif len(move_str) == 4:
        # Format: "e2e4" — source two chars, target two chars
        try:
            src = Position.from_algebraic(move_str[:2])
            tgt = Position.from_algebraic(move_str[2:])
        except (ValueError, IndexError):
            return None
        for action in legal_actions:
            if (
                action.action_kind == ActionKind.REGULAR
                and action.source == src
                and action.target == tgt
            ):
                return action
        return None

    return None  # unrecognised format → fallback


# ─────────────────────────────────────────────────────────────────────────────


def _path_clear_probability(
    board: QuantumBoard,
    source: Position,
    target: Position,
    *,
    ignore_piece_ids: frozenset[str] = frozenset(),
    ignore_squares: frozenset[Position] = frozenset(),
) -> float:
    """Return probability that every intermediate square on a sliding path is clear."""
    totals_by_piece: dict[str, float] = {}
    for square in squares_between(source, target):
        if square in ignore_squares:
            continue
        for blocker, prob in board.pieces_at(square):
            if blocker.piece_id in ignore_piece_ids or prob <= _PROB_EPS:
                continue
            total_q = totals_by_piece.get(blocker.piece_id, 0.0) + prob
            if total_q >= 1.0 - _PROB_EPS:
                return 0.0
            totals_by_piece[blocker.piece_id] = total_q

    clear_prob = 1.0
    for total_q in totals_by_piece.values():
        clear_prob *= max(0.0, 1.0 - total_q)
    return clear_prob


def _king_capture_success_probability(
    engine: QuantumChessEngine,
    action: BotAction,
    opp: Color,
) -> float:
    """Return attacker_prob * clear_path_prob * king_prob for a king capture."""
    if not action.is_capture:
        return 0.0
    attacker = engine.board.get_piece(action.piece_id)
    if attacker is None:
        return 0.0
    attacker_prob = attacker.probability_at(action.source)
    if attacker_prob <= _PROB_EPS:
        return 0.0
    cap_sq = _capture_square(engine, action)
    king_entries = [
        (p, prob)
        for p, prob in engine.board.pieces_at(cap_sq)
        if p.piece_type == PieceType.KING and p.color == opp and prob > _PROB_EPS
    ]
    if not king_entries:
        return 0.0
    king_piece, king_prob = max(king_entries, key=lambda item: (item[1], item[0].piece_id))
    clear_prob = 1.0
    if is_sliding_piece(attacker.piece_type):
        clear_prob = _path_clear_probability(
            engine.board,
            action.source,
            cap_sq,
            ignore_piece_ids=frozenset({attacker.piece_id, king_piece.piece_id}),
        )
    return attacker_prob * clear_prob * king_prob


def _recapture_probability(
    engine: QuantumChessEngine,
    action: BotAction,
    opp: Color,
) -> float:
    """Largest single-piece probability that `opp` can recapture on `action.target`."""
    board = engine.board
    attacker = board.get_piece(action.piece_id)
    if attacker is None:
        return 0.0

    target = action.target
    en_passant = board.en_passant
    if (
        en_passant.target_square == target
        and en_passant.capture_square is not None
        and en_passant.pawn_piece_id is not None
    ):
        captured_id: Optional[str] = en_passant.pawn_piece_id
    else:
        captured_id = engine.preferred_defender_id(attacker.color, target)

    # A succeeding sliding capture observes every square on its path empty.
    attacker_path: frozenset[Position] = (
        frozenset(squares_between(action.source, target))
        if is_sliding_piece(attacker.piece_type)
        else frozenset()
    )

    base_ignore_ids = {action.piece_id}
    if captured_id is not None:
        base_ignore_ids.add(captured_id)

    best_prob = 0.0
    with board.occupancy_index():
        for piece in board.pieces.values():
            if piece.color != opp or piece.is_eliminated():
                continue
            if piece.piece_id == captured_id:
                continue

            eliminated_on_path = 0.0
            if attacker_path:
                eliminated_on_path = sum(
                    p for sq, p in piece.branches.items() if sq in attacker_path
                )
                if 1.0 - eliminated_on_path <= _PROB_EPS:
                    continue

            scale = 1.0 / (1.0 - eliminated_on_path) if eliminated_on_path > _PROB_EPS else 1.0
            sliding = is_sliding_piece(piece.piece_type)
            ignore_ids = frozenset(base_ignore_ids | {piece.piece_id})

            for sq, raw_prob in piece.branches.items():
                if raw_prob <= _PROB_EPS or sq in attacker_path:
                    continue
                branch_prob = min(1.0, raw_prob * scale)
                if branch_prob <= best_prob:
                    continue
                if not is_valid_geometry(piece, sq, target, capture=True):
                    continue
                if sliding:
                    clear_prob = _path_clear_probability(
                        board,
                        sq,
                        target,
                        ignore_piece_ids=ignore_ids,
                        ignore_squares=attacker_path,
                    )
                    prob = branch_prob * clear_prob
                else:
                    prob = branch_prob
                if prob > best_prob:
                    best_prob = prob
                    if best_prob >= 1.0 - _PROB_EPS:
                        return 1.0
    return best_prob


def _tactical_override(
    engine: QuantumChessEngine,
    action_worst_scores: dict[BotAction, float],
    color: Color,
    current_best: BotAction,
    opp_legal_now: list[BotAction],
    *,
    legal_actions: Optional[list[BotAction]] = None,
) -> BotAction:
    """Hard post-minimax tactical filter.

    Priority 0 — Opponent king capture: scans ALL legal_actions.
    Priority 1 — King safety: capture attacker / split / move king.
    Priority 2 — Free captures.
    Priority 3 — No hanging pieces.
    Priority 4 — Minimax fallback.

    Anti-blunder: captures where attacker_value > victim_value AND recapture
    probability is at least 50% are excluded as a hard filter.
    """
    opp = opponent_color(color)

    # Is our king already under threat in the current position?
    king_threatened_now = (
        king_threat_from_actions(engine, opp_legal_now, defender_color=color) > 0.0
    )

    def _is_bad_trade(action: BotAction) -> bool:
        """True when a higher-value piece captures a lower-value defended piece."""
        if not action.is_capture:
            return False
        attacker = engine.board.get_piece(action.piece_id)
        if attacker is None:
            return False
        attacker_val = PIECE_VALUES.get(attacker.piece_type, 0.0)
        cap_sq = _capture_square(engine, action)
        victim_val = max(
            (PIECE_VALUES.get(p.piece_type, 0.0) * prob
             for p, prob in engine.board.pieces_at(cap_sq)
             if p.color == opp and prob > _PROB_EPS),
            default=0.0,
        )
        if attacker_val <= victim_val:
            return False  # equal-or-favorable trade — allow
        return _recapture_probability(engine, action, opp) >= 0.5

    # ── Priority 0: Opponent king capture (ALL legal_actions) ────────────
    # Scans every legal move, ordered by capture success probability so a
    # higher-probability king capture always beats a speculative one.
    _all_candidates: list[BotAction] = (
        legal_actions if legal_actions is not None else list(action_worst_scores.keys())
    )
    with engine.board.occupancy_index():
        _king_captures = [
            (prob, _kc)
            for _kc in _all_candidates
            if (prob := _king_capture_success_probability(engine, _kc, opp)) > _PROB_EPS
        ]
    _king_captures.sort(key=lambda item: (-item[0], item[1].short_label()))
    for _kc_prob, _kc in _king_captures:
        _kc_probe = engine.clone_for_simulation(_GreedySampler())
        _kc_out = apply_action(_kc_probe, _kc)
        if not _kc_out.success:
            continue
        _kc_opp = enumerate_legal_actions(_kc_probe, color=opp)
        if not king_threat_from_actions(_kc_probe, _kc_opp, defender_color=color) > 0.0:
            print(f"[TACTICAL] opponent king captured: {_kc.short_label()} (p={_kc_prob:.2f})")
            return _kc

    # ── Anti-blunder pre-filter ───────────────────────────────────────────
    # Hard-exclude bad trades from ALL candidates before building the probe
    # list.  If the current minimax best is itself a bad trade, replace it
    # with the best non-bad-trade alternative that was scored.
    with engine.board.occupancy_index():
        _bad_trades: frozenset[BotAction] = frozenset(
            a for a in _all_candidates if _is_bad_trade(a)
        )
    if current_best in _bad_trades:
        _safe_scored = [
            (a, s) for a, s in action_worst_scores.items() if a not in _bad_trades
        ]
        if _safe_scored:
            _repl = max(_safe_scored, key=lambda x: (x[1], x[0].short_label()))[0]
            print(f"[TACTICAL] anti-blunder: {current_best.short_label()} -> {_repl.short_label()}")
            current_best = _repl

    # ── Build ordered probe list ──────────────────────────────────────────
    # Exclude bad trades from the probe set.  King-moving actions are always
    # included when the king is threatened so no defensive reply is missed.
    _probe_n = TACTICAL_CHECK_TOP_N * 2 if king_threatened_now else TACTICAL_CHECK_TOP_N
    ordered = sorted(
        (a for a in action_worst_scores if a not in _bad_trades),
        key=lambda a: action_worst_scores[a],
        reverse=True,
    )[:_probe_n]
    if king_threatened_now:
        _king_moves = [
            a for a in action_worst_scores
            if (p := engine.board.get_piece(a.piece_id)) is not None
            and p.piece_type == PieceType.KING
            and a not in ordered
        ]
        ordered = list(ordered) + _king_moves
    if current_best not in ordered:
        ordered = [current_best] + list(ordered)

    # ── 1-ply simulation for each candidate ──────────────────────────────
    results: dict[BotAction, dict] = {}

    for action in ordered:
        probe = engine.clone_for_simulation(_GreedySampler())
        out = apply_action(probe, action)
        if not out.success:
            continue

        opp_after = enumerate_legal_actions(probe, color=opp)

        # --- King exposed after this move? ---
        king_exp = (
            king_threat_from_actions(probe, opp_after, defender_color=color) > 0.0
        )

        # --- Worst net material loss from opponent captures ---
        worst_loss = 0.0
        for reply in opp_after:
            if not reply.is_capture:
                continue
            cap_sq = _capture_square(probe, reply)
            for piece, prob in probe.board.pieces_at(cap_sq):
                if piece.color != color or prob < _PROB_EPS:
                    continue
                their = probe.board.get_piece(reply.piece_id)
                their_val = PIECE_VALUES.get(their.piece_type, 0.0) if their else 0.0
                net = PIECE_VALUES.get(piece.piece_type, 0.0) - their_val
                if net > worst_loss:
                    worst_loss = net

        # --- Free capture: we take something and opponent cannot retake ---
        is_free_cap = False
        free_cap_val = 0.0
        if action.is_capture:
            orig_sq = _capture_square(engine, action)
            free_cap_val = max(
                (PIECE_VALUES.get(p.piece_type, 0.0) * prob
                 for p, prob in engine.board.pieces_at(orig_sq)
                 if p.color == opp and prob > _PROB_EPS),
                default=0.0,
            )
            if free_cap_val > 0.0:
                can_recapture = any(
                    r.is_capture and _capture_square(probe, r) == action.target
                    for r in opp_after
                )
                is_free_cap = not can_recapture

        results[action] = {
            "king_exp":     king_exp,
            "worst_loss":   worst_loss,
            "is_free_cap":  is_free_cap,
            "free_cap_val": free_cap_val,
        }

    def _safe(a: BotAction) -> bool:
        d = results.get(a)
        return d is not None and not d["king_exp"] and d["worst_loss"] < TACTICAL_LOSS_THRESHOLD

    # ── Priority 1: King safety ───────────────────────────────────────────
    if king_threatened_now:
        king_safe = [a for a in results if not results[a]["king_exp"]]

        # Step 1 — Identify which opponent pieces are threatening our king
        _our_king_squares = frozenset(
            src
            for p in engine.board.pieces.values()
            if p.color == color and p.piece_type == PieceType.KING and not p.is_eliminated()
            for src, prob in p.branches.items()
            if prob > _PROB_EPS
        )
        _attacker_ids = frozenset(
            a.piece_id
            for a in opp_legal_now
            if a.is_capture and a.target in _our_king_squares
        )

        # Priority 1a — Capture the attacker (safest resolution)
        _attacker_captures = [
            a for a in king_safe
            if a.is_capture and any(
                p.piece_id in _attacker_ids and prob > _PROB_EPS
                for p, prob in engine.board.pieces_at(_capture_square(engine, a))
            )
        ]
        if _attacker_captures:
            chosen = max(_attacker_captures, key=lambda a: (action_worst_scores.get(a, _NEG_INF), a.short_label()))
            print(f"[TACTICAL] king safety - capturing attacker: {chosen.short_label()}")
            return chosen

        # Priority 1b — Split the king (enters superposition, harder to target)
        king_splits = [
            a for a in king_safe
            if a.action_kind == ActionKind.SPLIT
            and (p := engine.board.get_piece(a.piece_id)) is not None
            and p.piece_type == PieceType.KING
        ]
        if king_splits:
            chosen = max(king_splits, key=lambda a: (action_worst_scores.get(a, _NEG_INF), a.short_label()))
            print(f"[TACTICAL] king safety override (split): {chosen.short_label()}")
            return chosen

        # Priority 1c — Any other safe move (block or king move)
        if king_safe:
            chosen = max(king_safe, key=lambda a: (action_worst_scores.get(a, _NEG_INF), a.short_label()))
            print(f"[TACTICAL] king safety override: {chosen.short_label()}")
            return chosen

        # No king-safe move found in the probed set — keep minimax result
        return current_best

    # ── Priority 2: Free captures ─────────────────────────────────────────
    free_caps = [a for a in results if results[a]["is_free_cap"] and _safe(a)]
    if free_caps:
        chosen = max(free_caps, key=lambda a: (results[a]["free_cap_val"], a.short_label()))
        print(
            f"[TACTICAL] free capture selected: {chosen.short_label()}"
            f"  (val={results[chosen]['free_cap_val']:.1f})"
        )
        return chosen

    # ── Priority 3 & 4: Reject unsafe, pick best safe ────────────────────
    cur = results.get(current_best)
    if cur is not None:
        if cur["king_exp"] or cur["worst_loss"] >= TACTICAL_LOSS_THRESHOLD:
            safe_alts = [a for a in results if _safe(a)]
            if safe_alts:
                chosen = max(safe_alts, key=lambda a: (action_worst_scores.get(a, _NEG_INF), a.short_label()))
                reason = "exposes king" if cur["king_exp"] else f"hanging loss {cur['worst_loss']:.1f}"
                print(
                    f"[TACTICAL] rejecting {current_best.short_label()}"
                    f" ({reason}) → {chosen.short_label()}"
                )
                return chosen

    return current_best


def evaluate_classical(state: QuantumChessEngine, color: Color) -> float:
    """Classical leaf evaluator: material count plus a small quantum-superposition bonus.

    Responsibility separation
    ------------------------
    This function answers "how good is THIS board state?" without any knowledge
    of the probability that we ended up here.  The probability belongs to the
    EV computation in the minimax loop:

        ev += probability * evaluate_classical(branch_state)

    That single location is the ONLY place probabilities enter the search.

    For pieces in quantum superposition the function treats each non-eliminated
    piece as fully present for the material term (existence probability is
    already captured by the EV loop weight).  A small per-extra-branch bonus
    is also awarded so that states where more of our pieces occupy multiple
    squares are preferred over states where all pieces are deterministic,
    breaking ties in favour of quantum activity without overriding material.

    Components
    ----------
    material      – Σ piece_value for each non-eliminated piece.
    quantum_bonus – Σ (len(branches) - 1) × QUANTUM_BONUS_PER_BRANCH for each
                    non-eliminated piece.  Zero for classical (single-branch)
                    pieces; positive when a piece occupies multiple squares.
    win/loss      – Overrides all other terms when a winner is determined.
    """
    opponent = opponent_color(color)

    if state.board.winner == color:
        return _WIN_SCORE
    if state.board.winner == opponent:
        return _LOSS_SCORE

    my_material = 0.0
    my_qbonus   = 0.0
    opp_material = 0.0
    opp_qbonus   = 0.0

    for piece in state.board.pieces.values():
        if piece.is_eliminated():
            continue
        val     = PIECE_VALUES[piece.piece_type]
        extra   = max(0, len(piece.branches) - 1) * QUANTUM_BONUS_PER_BRANCH
        if piece.color == color:
            my_material += val
            my_qbonus   += extra
        else:
            opp_material += val
            opp_qbonus   += extra

    score = 10.0 * (my_material - opp_material) + (my_qbonus - opp_qbonus)

    if _EVAL_DEBUG:
        print(
            f"[EVAL] mat_me={my_material:.1f} mat_opp={opp_material:.1f}"
            f" qbonus_me={my_qbonus:.2f} qbonus_opp={opp_qbonus:.2f}"
            f" => {score:.3f}"
        )
        if my_qbonus > 0 or opp_qbonus > 0:
            print(f"[QBONUS] my={my_qbonus:.2f}  opp={opp_qbonus:.2f}  net={my_qbonus - opp_qbonus:.2f}")

    return score


@dataclass
class SplitMindBotController:
    """SplitMind — depth-2 expectiminimax with deterministic quantum enforcement."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        # Use a separately-seeded RNG for opening selection so that the
        # injection _rng sequence is unaffected by adding the opening book.
        _book_seed = (self.seed * 6364136223846793005 + 1) if self.seed is not None else None
        self._selected_opening_index: int = random.Random(_book_seed).randrange(
            len(_OPENING_BOOK)
        )

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        deadline: Optional[float] = None,
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        # Define opponent here so the opening book block (which runs before the
        # main minimax setup) can reference it without UnboundLocalError.
        opponent = opponent_color(self.color)

        if _RUNTIME_DEBUG:
            print(f"[BOT] SimpleMinimaxBotController.choose_action CALLED")
            print(f"[BOT] FILE: {_VERSION_TAG}")
            print(f"[BOT] color={self.color.value}  CLASSICAL_MODE={CLASSICAL_MODE}  EV_WEIGHT={EV_WEIGHT}")
            print(f"[BOT] legal_actions={len(legal_actions)}  max_move_time_ms={self.max_move_time_ms}")

        # ── Opening book ──────────────────────────────────────────────────────
        # Compute the ply index for this controller's color, then try to play
        # the corresponding book move.  Falls back to minimax if the move is
        # not legal in the current position (position diverged from theory).
        _ply_index = (engine.board.move_number - 1) * 2 + (
            0 if self.color == Color.WHITE else 1
        )
        _opening = _OPENING_BOOK[self._selected_opening_index]
        if _ply_index < len(_opening):
            _book_move_str = _opening[_ply_index]
            _book_action = _parse_opening_move_str(_book_move_str, list(legal_actions))
            if _book_action is not None:
                print(f"[OPENING] {_book_move_str}  (opening {self._selected_opening_index + 1}, ply {_ply_index})")
                return BotDecision(
                    action=_book_action,
                    chosen_score=None,
                    candidate_count=len(legal_actions),
                    decision_time_ms=(time.perf_counter() - start) * 1000.0,
                    diagnostics={
                        "search_mode": "opening_book",
                        "deterministic": True,
                        "opening_index": self._selected_opening_index,
                        "ply_index": _ply_index,
                        "move_str": _book_move_str,
                    },
                )
            else:
                print(
                    f"[OPENING] fallback — '{_book_move_str}' not legal at ply {_ply_index}"
                    f"  (opening {self._selected_opening_index + 1})"
                )
        # ─────────────────────────────────────────────────────────────────────

        effective_deadline = deadline_at_monotonic if deadline_at_monotonic is not None else deadline
        configured_budget_ms = (
            self.max_move_time_ms
            if self.max_move_time_ms is not None and self.max_move_time_ms > 0
            else None
        )
        hard_deadline: Optional[float] = (
            start + (configured_budget_ms / 1000.0)
            if configured_budget_ms is not None
            else None
        )
        if effective_deadline is not None:
            hard_deadline = (
                effective_deadline
                if hard_deadline is None
                else min(hard_deadline, effective_deadline)
            )
        soft_deadline: Optional[float] = (
            start + (max(0.0, hard_deadline - start) * SOFT_TIMEOUT_FRACTION)
            if hard_deadline is not None
            else None
        )
        timeout_triggered = False

        def _should_stop_for_timeout() -> bool:
            nonlocal timeout_triggered
            if soft_deadline is None or time.perf_counter() < soft_deadline:
                return False
            if not timeout_triggered:
                timeout_triggered = True
                print("SimpleMinimax timeout triggered")
            return True

        candidate_actions = _select_candidate_actions(engine, list(legal_actions))
        if not candidate_actions:
            # Only reachable if legal_actions was empty — already guarded upstream.
            regular_only = [a for a in legal_actions if a.action_kind == ActionKind.REGULAR]
            fallback_action = _select_fallback_action(regular_only) if regular_only else legal_actions[0]
            print("Fallback move used")
            if _RUNTIME_DEBUG:
                print(f"[OVERRIDE] fallback triggered: no_candidate_actions")
                print(f"[BOT] FINAL CHOICE: {fallback_action.short_label()}  score=None  (fallback)")
            decision_debug = self._build_decision_debug(
                action=fallback_action,
                score=None,
                pre_minimax_score=None,
                worst_reply_score=None,
                used_fallback=True,
                timeout_triggered=timeout_triggered,
            )
            return BotDecision(
                action=fallback_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "search_mode": "simple_minimax_2ply",
                    "classical_mode": CLASSICAL_MODE,
                    "eval_function": "evaluate_classical",
                    "depth": FIXED_SEARCH_DEPTH,
                    "deterministic": not timeout_triggered,
                    "fallback": "no_regular_actions",
                    "used_fallback": True,
                    "timeout_triggered": timeout_triggered,
                    "budget_ms": configured_budget_ms,
                    "decision_debug": decision_debug,
                },
            )

        best_action = candidate_actions[0]
        best_score = _NEG_INF
        root_evaluated = 0
        reply_evaluated = 0
        stochastic_outcomes_considered = 0
        action_pre_scores: dict[BotAction, float] = {}
        action_worst_scores: dict[BotAction, float] = {}

        for action in candidate_actions:
            if _should_stop_for_timeout():
                break

            first_outcomes = self._simulate_outcomes(engine, action)
            if not first_outcomes:
                continue

            if _EV_DEBUG:
                prob_sum = sum(p for p, _ in first_outcomes)
                print(f"[PROB] {action.short_label()} outcomes={len(first_outcomes)} sum={prob_sum:.8f}")

            expected_worst_score = 0.0
            expected_pre_score = 0.0
            worst_branch_score = _POS_INF   # minimum state_worst_score across all quantum branches
            action_timed_out = False

            for first_probability, first_state in first_outcomes:
                expected_pre_score += first_probability * evaluate_classical(first_state, self.color)

                if _should_stop_for_timeout():
                    action_timed_out = True
                    break

                opponent_actions = _filter_actions_for_minimax(
                    order_actions(
                        first_state,
                        enumerate_legal_actions(first_state, color=opponent),
                    ),
                    preserve_order=True,
                )

                if not opponent_actions:
                    state_worst_score = evaluate_classical(first_state, self.color)
                else:
                    state_worst_score = _POS_INF
                    successful_replies = 0
                    for opponent_action in opponent_actions:
                        if _should_stop_for_timeout():
                            action_timed_out = True
                            break

                        expected_reply_score, worst_reply_leaf, outcome_count = self._expected_leaf_score_after_action(
                            first_state,
                            opponent_action,
                        )
                        if expected_reply_score is None:
                            continue

                        # Blend EV and worst-case at the leaf level so the opponent's
                        # score already reflects downside risk before the minimax min
                        # is taken.  This surfaces variance that would otherwise be
                        # invisible when a single EV number hides a catastrophic branch.
                        blended_reply_score = (
                            EV_WEIGHT * expected_reply_score
                            + (1.0 - EV_WEIGHT) * worst_reply_leaf
                        )

                        reply_evaluated += 1
                        successful_replies += 1
                        stochastic_outcomes_considered += outcome_count
                        if blended_reply_score < state_worst_score:
                            state_worst_score = blended_reply_score

                    if action_timed_out:
                        break

                    if successful_replies == 0:
                        state_worst_score = evaluate_classical(first_state, self.color)

                expected_worst_score += first_probability * state_worst_score
                # Track the worst outcome across all quantum branches (downside risk).
                if state_worst_score < worst_branch_score:
                    worst_branch_score = state_worst_score

            if action_timed_out:
                break

            root_evaluated += 1
            stochastic_outcomes_considered += len(first_outcomes)

            # Fallback: single-branch move has worst == EV (no variance)
            if worst_branch_score == _POS_INF:
                worst_branch_score = expected_worst_score

            # Combined score: EV_WEIGHT of long-term EV + (1-EV_WEIGHT) of worst-case
            # branch.  This ensures the bot cannot be lured into high-variance lines
            # whose downside is catastrophic, even when the expected value is positive.
            combined_score = (
                EV_WEIGHT * expected_worst_score
                + (1.0 - EV_WEIGHT) * worst_branch_score
            )

            action_pre_scores[action] = expected_pre_score
            action_worst_scores[action] = combined_score

            if _EV_DEBUG:
                print(
                    f"[EV] {action.short_label()} "
                    f"ev={expected_worst_score:.4f} "
                    f"worst_branch={worst_branch_score:.4f} "
                    f"combined={combined_score:.4f}"
                )

            if combined_score > best_score:
                best_score = combined_score
                best_action = action
            elif (
                abs(combined_score - best_score) <= 1e-9
                and action.short_label() < best_action.short_label()
            ):
                best_action = action

        if root_evaluated == 0:
            _fb_opp_legal = enumerate_legal_actions(engine, color=opponent)
            _fb_scores = _build_static_fallback_scores(
                engine,
                candidate_actions,
                list(legal_actions),
                self.color,
                _fb_opp_legal,
            )
            fallback_action = (
                max(_fb_scores, key=lambda a: (_fb_scores[a], a.short_label()))
                if _fb_scores
                else candidate_actions[0]
            )
            fallback_action = _tactical_override(
                engine,
                _fb_scores,
                self.color,
                fallback_action,
                _fb_opp_legal,
                legal_actions=list(legal_actions),
            )

            print("Fallback move used")
            if _RUNTIME_DEBUG:
                print(f"[OVERRIDE] fallback triggered: no_successful_simulations")
                print(f"[BOT] FINAL CHOICE: {fallback_action.short_label()}  score=None  (fallback)")
            decision_debug = self._build_decision_debug(
                action=fallback_action,
                score=None,
                pre_minimax_score=None,
                worst_reply_score=None,
                used_fallback=True,
                timeout_triggered=timeout_triggered,
            )
            return BotDecision(
                action=fallback_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "search_mode": "simple_minimax_2ply",
                    "classical_mode": CLASSICAL_MODE,
                    "eval_function": "evaluate_classical",
                    "depth": FIXED_SEARCH_DEPTH,
                    "deterministic": not timeout_triggered,
                    "used_fallback": True,
                    "timeout_triggered": timeout_triggered,
                    "budget_ms": configured_budget_ms,
                    "fallback": "no_successful_simulations",
                    "decision_debug": decision_debug,
                },
            )

        # ── Post-minimax overrides ───────────────────────────────────────────
        _minimax_best_score = best_score

        # 1. Safety filters: blunders and bad trades
        _blunder_set = frozenset(
            a for a, s in action_worst_scores.items()
            if s < _minimax_best_score - BLUNDER_THRESHOLD
        )
        _bad_trade_set = frozenset(
            a for a, s in action_worst_scores.items()
            if _is_bad_trade_capture(engine, a, s, _minimax_best_score)
        )
        _excluded = _blunder_set | _bad_trade_set

        if best_action in _bad_trade_set:
            _valid = [(a, s) for a, s in action_worst_scores.items() if a not in _excluded]
            if _valid:
                _alt, _alts = max(_valid, key=lambda x: (x[1], x[0].short_label()))
                print(f"[TRADE BLOCKED] {best_action.short_label()} -> {_alt.short_label()}")
                best_action, best_score = _alt, _alts

        # 2. King safety: compute once, reuse in tactical override
        _opp_legal_for_safety = enumerate_legal_actions(engine, color=opponent)
        _king_in_danger = (
            king_threat_from_actions(engine, _opp_legal_for_safety, defender_color=self.color) > 0.0
        )
        if _king_in_danger:
            _raw = max(action_worst_scores.items(), key=lambda x: (x[1], x[0].short_label()))
            best_action, best_score = _raw[0], _raw[1]
            print(f"[KING SAFETY] move {engine.board.move_number}: {best_action.short_label()}")

        # 3. Tactical hard filter: opponent king capture, hanging pieces, king splits
        _pre_tactical_best = best_action
        best_action = _tactical_override(
            engine, action_worst_scores, self.color, best_action, _opp_legal_for_safety,
            legal_actions=list(legal_actions),
        )
        best_score = action_worst_scores.get(best_action, best_score)
        _tactical_rejected = (
            _pre_tactical_best if best_action != _pre_tactical_best else None
        )

        # ── FINAL QUANTUM OVERRIDE ────────────────────────────────────────────
        # Only consider splits that were actually scored in action_worst_scores,
        # and never override when the king is in danger or when the chosen move
        # is a capture (including captures selected by _tactical_override).
        # Margin stays just below one pawn (10.0) minus quantum bonus (0.3).
        _SPLIT_FORCE_MARGIN = 9.0

        if not _king_in_danger and not best_action.is_capture:
            _q_count  = count_quantum_pieces(engine, self.color)
            _q_splits = [
                a for a in action_worst_scores
                if a.action_kind == ActionKind.SPLIT and a != _tactical_rejected
            ]

            if _q_splits:
                _q_best = max(
                    _q_splits,
                    key=lambda a: (action_worst_scores[a], a.short_label()),
                )
                _q_best_score = action_worst_scores[_q_best]
                _ref_best     = max(_minimax_best_score, best_score)
                _q_gap        = _ref_best - _q_best_score

                _q_force    = (_q_count == 0) and (_q_gap <= _SPLIT_FORCE_MARGIN)
                _q_periodic = (engine.board.move_number % 3 == 0) and (_q_gap <= _SPLIT_FORCE_MARGIN)
                _q_prefer   = (_q_best_score >= _ref_best - 5.0)

                if _q_force:
                    print(f"[QUANTUM FORCE] 0 pieces in superposition, move {engine.board.move_number}: {_q_best.short_label()}")
                    best_action, best_score = _q_best, _q_best_score
                elif _q_periodic:
                    print(f"[QUANTUM PERIODIC] move {engine.board.move_number}: {_q_best.short_label()}")
                    best_action, best_score = _q_best, _q_best_score
                elif _q_prefer:
                    print(f"[QUANTUM PREFER] {_q_best.short_label()}")
                    best_action, best_score = _q_best, _q_best_score
        # ─────────────────────────────────────────────────────────────────────

        selected_pre_score = action_pre_scores.get(best_action)
        selected_worst_reply_score = action_worst_scores.get(best_action)
        if _RUNTIME_DEBUG:
            print(
                f"[BOT] FINAL CHOICE: {best_action.short_label()}"
                f"  score={best_score:.4f}"
                f"  root_evaluated={root_evaluated}"
                f"  timeout={timeout_triggered}"
            )
        decision_debug = self._build_decision_debug(
            action=best_action,
            score=best_score,
            pre_minimax_score=selected_pre_score,
            worst_reply_score=selected_worst_reply_score,
            used_fallback=False,
            timeout_triggered=timeout_triggered,
        )

        return BotDecision(
            action=best_action,
            chosen_score=best_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "search_mode": "simple_minimax_2ply",
                "classical_mode": CLASSICAL_MODE,
                "eval_function": "evaluate_classical",
                "depth": FIXED_SEARCH_DEPTH,
                "deterministic": not timeout_triggered,
                "expected_value": True,
                "symmetric_expectiminimax": True,
                "move_ordering": True,
                "ev_weight": EV_WEIGHT,
                "worst_case_weight": round(1.0 - EV_WEIGHT, 10),
                "used_fallback": False,
                "timeout_triggered": timeout_triggered,
                "budget_ms": configured_budget_ms,
                "root_evaluated": root_evaluated,
                "reply_evaluated": reply_evaluated,
                "stochastic_outcomes": stochastic_outcomes_considered,
                "max_actions": MAX_ACTIONS,
                "max_total_branches": MAX_TOTAL_BRANCHES,
                "max_branch_per_piece": MAX_BRANCH_PER_PIECE,
                "decision_debug": decision_debug,
            },
        )

    def _build_decision_debug(
        self,
        *,
        action: BotAction,
        score: Optional[float],
        pre_minimax_score: Optional[float],
        worst_reply_score: Optional[float],
        used_fallback: bool,
        timeout_triggered: bool,
    ) -> dict[str, object]:
        action_type = "capture" if action.is_capture else action.action_kind.value
        return {
            "selected_action": action.short_label(),
            "action_type": action_type,
            "score": score,
            "pre_minimax_score": pre_minimax_score,
            "worst_reply_score": worst_reply_score,
            "used_fallback": used_fallback,
            "timeout_triggered": timeout_triggered,
            "top_reasons": self._top_reasons(
                action=action,
                pre_minimax_score=pre_minimax_score,
                worst_reply_score=worst_reply_score,
                used_fallback=used_fallback,
                timeout_triggered=timeout_triggered,
            ),
        }

    def _top_reasons(
        self,
        *,
        action: BotAction,
        pre_minimax_score: Optional[float],
        worst_reply_score: Optional[float],
        used_fallback: bool,
        timeout_triggered: bool,
    ) -> list[str]:
        if used_fallback:
            if timeout_triggered and action.is_capture:
                return ["fallback used due to timeout, prioritized capture"]
            if timeout_triggered and _fallback_center_score(action.target) > 0.0:
                return ["fallback used due to timeout, prioritized center control"]
            if timeout_triggered:
                return ["fallback used due to timeout, selected highest-scored static fallback"]
            return ["fallback used because no evaluated minimax move was available"]

        reasons: list[str] = []
        if action.is_capture and pre_minimax_score is not None and pre_minimax_score > 0.0:
            reasons.append("selected because capture improves material advantage")
        elif action.is_capture:
            reasons.append("selected because capture had strongest minimax outcome")
        else:
            reasons.append("selected as highest minimax score")

        if worst_reply_score is not None:
            reasons.append("selected due to opponent threat reduction")
        if timeout_triggered:
            reasons.append("search stopped early after soft time budget")
        return reasons

    def _simulate_outcomes(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
    ) -> list[tuple[float, QuantumChessEngine]]:
        if _SIMULATION_DEBUG:
            _snapshot = engine.board.copy()

        if CLASSICAL_MODE:
            # Dual-branch classical path: runs the same quantum branching loop as
            # the full quantum path, but caps the result at CLASSICAL_MAX_OUTCOMES=2
            # outcomes after a capture-prioritised selection step.
            #
            # For each Bernoulli event (piece in superposition) the loop generates
            # all branches exactly as in quantum mode.  After collection, outcomes
            # are partitioned into capture-succeeding and other.  We always take:
            #   1. The highest-probability capture-succeeding branch (if any).
            #   2. The highest-probability remaining branch (up to cap).
            #
            # This guarantees the minimax sees material threats even when the
            # capturing piece has low probability at the attacking square — the
            # capture-threat branch is never silently discarded.
            #
            # Unlike greedy sampling, the capture-failing branch (attacker observed
            # absent) is also retained as a legitimate outcome rather than being
            # treated as a silent pass-through, so expected values correctly reflect
            # the probability-weighted mix of capture and no-capture outcomes.
            pending: list[tuple[tuple[bool, ...], float]] = [((), 1.0)]
            raw: list[tuple[float, QuantumChessEngine, bool]] = []  # (prob, state, capture_ok)
            outcomes: list[tuple[float, QuantumChessEngine]] = []

            while pending:
                decision_prefix, prefix_probability = pending.pop()
                if prefix_probability <= _PROB_EPS:
                    continue

                probe_engine = engine.clone_for_simulation(
                    _PrefixOutcomeSampler(decision_prefix)
                )

                try:
                    outcome = apply_action(probe_engine, action)
                except _BranchNeeded as branch:
                    present_probability = branch.probability
                    absent_probability = 1.0 - present_probability
                    if present_probability > _PROB_EPS:
                        pending.append((decision_prefix + (True,), prefix_probability * present_probability))
                    if absent_probability > _PROB_EPS:
                        pending.append((decision_prefix + (False,), prefix_probability * absent_probability))
                    continue

                if not outcome.success:
                    continue

                enforce_branch_limits(probe_engine)
                raw.append((prefix_probability, probe_engine, outcome.capture_succeeded is True))

            if raw:
                # Partition: capture-succeeding branches always come first.
                capture_branches = sorted(
                    [(p, s) for p, s, cs in raw if cs],
                    key=lambda x: x[0], reverse=True,
                )
                other_branches = sorted(
                    [(p, s) for p, s, cs in raw if not cs],
                    key=lambda x: x[0], reverse=True,
                )
                selected: list[tuple[float, QuantumChessEngine]] = []
                if capture_branches:
                    selected.append(capture_branches[0])
                if other_branches and len(selected) < CLASSICAL_MAX_OUTCOMES:
                    selected.append(other_branches[0])
                if len(selected) < CLASSICAL_MAX_OUTCOMES and len(capture_branches) > 1:
                    selected.append(capture_branches[1])

                outcomes = self._prune_and_normalize_outcomes(selected)

        else:
            # Quantum path: exhaustively explore all Bernoulli decision branches.
            outcomes = exact_action_outcomes(engine, action, prob_eps=_PROB_EPS) or []
            for _, probe_engine in outcomes:
                enforce_branch_limits(probe_engine)
            outcomes = self._prune_and_normalize_outcomes(outcomes)

        if _SIMULATION_DEBUG:
            assert engine.board == _snapshot, (
                f"_simulate_outcomes mutated the input engine! "
                f"action={action.short_label()}"
            )

        return outcomes

    def _expected_leaf_score_after_action(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
    ) -> tuple[Optional[float], Optional[float], int]:
        """Return (expected_ev, worst_leaf_score, outcome_count) for one action.

        expected_ev      – probability-weighted average of evaluate_classical across
                           all quantum outcomes (long-term thinking).
        worst_leaf_score – minimum evaluate_classical across all quantum outcomes
                           (short-term safety).  Equal to expected_ev when there is
                           only one outcome (no quantum variance).
        """
        outcomes = self._simulate_outcomes(engine, action)
        if not outcomes:
            return None, None, 0

        # Probabilities belong here, in the EV computation — not inside the evaluator.
        leaf_scores = [
            evaluate_classical(state, self.color) for _, state in outcomes
        ]
        expected_score = sum(
            probability * score for (probability, _), score in zip(outcomes, leaf_scores)
        )
        worst_leaf_score = min(leaf_scores)
        return expected_score, worst_leaf_score, len(outcomes)

    def _prune_and_normalize_outcomes(
        self,
        outcomes: list[tuple[float, QuantumChessEngine]],
    ) -> list[tuple[float, QuantumChessEngine]]:
        filtered = [item for item in outcomes if item[0] > _PROB_EPS]
        if not filtered:
            return []

        if len(filtered) > MAX_STOCHASTIC_OUTCOMES:
            filtered.sort(key=lambda item: item[0], reverse=True)
            filtered = filtered[:MAX_STOCHASTIC_OUTCOMES]

        total_probability = sum(probability for probability, _ in filtered)
        if total_probability <= _PROB_EPS:
            return []

        return [
            (probability / total_probability, state)
            for probability, state in filtered
        ]
