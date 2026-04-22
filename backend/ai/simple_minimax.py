"""Deterministic baseline minimax controller with strict branch caps."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.evaluation import (
    expected_material,
    king_existence_probability,
    opponent_color,
)
from backend.ai.models import ActionKind, AgentIdentity, BotAction, BotDecision, Color
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.quantum.geometry import squares_between
from backend.quantum.models import QuantumPiece
from backend.state import PieceType, Position

FIXED_SEARCH_DEPTH = 2
MAX_ACTIONS = 20
MAX_TOTAL_BRANCHES = 20
MAX_BRANCH_PER_PIECE = 3

_WIN_SCORE = 100000.0
_LOSS_SCORE = -100000.0
_NEG_INF = float("-inf")
_POS_INF = float("inf")
_PROB_EPS = 1e-12
MAX_STOCHASTIC_OUTCOMES = 24

_CORE_CENTER = {
    "d4", "e4", "d5", "e5",
}
_INNER_RING_CENTER = {
    "c3", "d3", "e3", "f3",
    "c4", "f4",
    "c5", "f5",
    "c6", "d6", "e6", "f6",
}


class _BranchNeeded(RuntimeError):
    """Raised by the sampler to request branching on one Bernoulli outcome."""

    def __init__(self, probability: float) -> None:
        super().__init__("Bernoulli branch required")
        self.probability = max(0.0, min(1.0, probability))


class _PrefixOutcomeSampler:
    """Replays one Bernoulli decision prefix, then asks the caller to branch."""

    def __init__(self, prefix: tuple[bool, ...]) -> None:
        self._prefix = prefix
        self._index = 0

    def bernoulli(self, probability: float) -> bool:
        if self._index < len(self._prefix):
            value = self._prefix[self._index]
            self._index += 1
            return value
        raise _BranchNeeded(probability)


def _total_branch_count(board: QuantumBoard) -> int:
    return sum(
        len(piece.branches)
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
    """Enforce strict branch caps by pruning least-probable branches."""
    board = engine.board

    _prune_piece_branch_limit(board)

    while _total_branch_count(board) > MAX_TOTAL_BRANCHES:
        candidate = _next_global_prune_candidate(board)
        if candidate is None:
            break
        piece, square = candidate
        piece.remove_square(square)
        _renormalize_piece(piece)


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


def evaluate_simple(state: QuantumChessEngine, color: Color) -> float:
    """Simple state score used by SimpleMinimaxBot."""
    opponent = opponent_color(color)

    if state.board.winner == color:
        return _WIN_SCORE
    if state.board.winner == opponent:
        return _LOSS_SCORE

    king_existence_diff = (
        king_existence_probability(state.board, color)
        - king_existence_probability(state.board, opponent)
    )
    expected_material_diff = (
        expected_material(state.board, color)
        - expected_material(state.board, opponent)
    )

    my_actions = _filter_actions_for_minimax(enumerate_legal_actions(state, color=color))
    opponent_actions = _filter_actions_for_minimax(enumerate_legal_actions(state, color=opponent))
    mobility_diff = len(my_actions) - len(opponent_actions)
    total_branch_count = _total_branch_count(state.board)

    return (
        (100.0 * king_existence_diff)
        + (10.0 * expected_material_diff)
        + float(mobility_diff)
        - (0.1 * float(total_branch_count))
    )


@dataclass
class SimpleMinimaxBotController:
    """Deterministic depth-2 minimax baseline with strict branch controls."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        deadline: Optional[float] = None,
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        _ = deadline if deadline_at_monotonic is None else deadline_at_monotonic

        ordered_legal_actions = order_actions(engine, list(legal_actions))
        candidate_actions = _filter_actions_for_minimax(ordered_legal_actions, preserve_order=True)
        if not candidate_actions:
            fallback_action = legal_actions[0]
            return BotDecision(
                action=fallback_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "search_mode": "simple_minimax_2ply",
                    "depth": FIXED_SEARCH_DEPTH,
                    "fallback": "no_regular_actions",
                },
            )

        opponent = opponent_color(self.color)
        best_action = candidate_actions[0]
        best_score = _NEG_INF
        root_evaluated = 0
        reply_evaluated = 0
        stochastic_outcomes_considered = 0

        for action in candidate_actions:
            first_outcomes = self._simulate_outcomes(engine, action)
            if not first_outcomes:
                continue

            root_evaluated += 1
            stochastic_outcomes_considered += len(first_outcomes)

            expected_worst_score = 0.0
            for first_probability, first_state in first_outcomes:
                opponent_actions = _filter_actions_for_minimax(
                    order_actions(
                        first_state,
                        enumerate_legal_actions(first_state, color=opponent),
                    ),
                    preserve_order=True,
                )

                if not opponent_actions:
                    state_worst_score = evaluate_simple(first_state, self.color)
                else:
                    state_worst_score = _POS_INF
                    successful_replies = 0
                    for opponent_action in opponent_actions:
                        expected_reply_score, outcome_count = self._expected_leaf_score_after_action(
                            first_state,
                            opponent_action,
                        )
                        if expected_reply_score is None:
                            continue

                        reply_evaluated += 1
                        successful_replies += 1
                        stochastic_outcomes_considered += outcome_count
                        if expected_reply_score < state_worst_score:
                            state_worst_score = expected_reply_score

                    if successful_replies == 0:
                        state_worst_score = evaluate_simple(first_state, self.color)

                expected_worst_score += first_probability * state_worst_score

            if expected_worst_score > best_score:
                best_score = expected_worst_score
                best_action = action
            elif (
                abs(expected_worst_score - best_score) <= 1e-9
                and action.short_label() < best_action.short_label()
            ):
                best_action = action

        if root_evaluated == 0:
            fallback_action = candidate_actions[0]
            return BotDecision(
                action=fallback_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "search_mode": "simple_minimax_2ply",
                    "depth": FIXED_SEARCH_DEPTH,
                    "fallback": "no_successful_simulations",
                },
            )

        return BotDecision(
            action=best_action,
            chosen_score=best_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "search_mode": "simple_minimax_2ply",
                "depth": FIXED_SEARCH_DEPTH,
                "deterministic": True,
                "expected_value": True,
                "symmetric_expectiminimax": True,
                "move_ordering": True,
                "root_evaluated": root_evaluated,
                "reply_evaluated": reply_evaluated,
                "stochastic_outcomes": stochastic_outcomes_considered,
                "max_actions": MAX_ACTIONS,
                "max_total_branches": MAX_TOTAL_BRANCHES,
                "max_branch_per_piece": MAX_BRANCH_PER_PIECE,
            },
        )

    def _simulate_outcomes(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
    ) -> list[tuple[float, QuantumChessEngine]]:
        pending: list[tuple[tuple[bool, ...], float]] = [((), 1.0)]
        outcomes: list[tuple[float, QuantumChessEngine]] = []

        while pending:
            decision_prefix, prefix_probability = pending.pop()
            if prefix_probability <= _PROB_EPS:
                continue

            probe_engine = QuantumChessEngine(
                board=engine.board.copy(),
                sampler=_PrefixOutcomeSampler(decision_prefix),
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
            outcomes.append((prefix_probability, probe_engine))

        if not outcomes:
            return []

        outcomes = self._prune_and_normalize_outcomes(outcomes)
        return outcomes

    def _expected_leaf_score_after_action(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
    ) -> tuple[Optional[float], int]:
        outcomes = self._simulate_outcomes(engine, action)
        if not outcomes:
            return None, 0

        expected_score = sum(
            probability * evaluate_simple(state, self.color)
            for probability, state in outcomes
        )
        return expected_score, len(outcomes)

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
