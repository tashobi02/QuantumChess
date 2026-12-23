"""Shared controller catalog and bot implementations."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass
from typing import Optional

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.evaluation import (
    PIECE_VALUES,
    center_control_score,
    expected_capture_value,
    expected_material,
    opponent_color,
    score_position,
)
from backend.ai.models import ActionKind, AgentIdentity, BotAction, BotDecision, Color, Controller
from backend.ai.outcomes import exact_action_outcomes
from backend.ai.simple_minimax import SplitMindBotController
from backend.quantum import QuantumBoard, QuantumChessEngine, RandomBernoulliSampler
from backend.quantum.constants import EPSILON
from backend.quantum.geometry import is_sliding_piece, is_valid_geometry, squares_between
from backend.state import PieceType, Position

_MATERIAL_WEIGHT = 10.0
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ControllerDefinition:
    """Catalog metadata shared by CLI and GUI surfaces."""

    key: str
    label: str
    kind: str
    strategy_name: str = ""
    version: str = ""


@dataclass
class HumanController:
    """Marker controller for human-operated sides."""

    color: Color
    agent_identity: AgentIdentity

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        raise RuntimeError("Human controllers do not choose actions automatically.")


@dataclass
class RandomBotController:
    """Baseline bot that samples uniformly from legal actions."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        action = self._rng.choice(list(legal_actions))
        return BotDecision(
            action=action,
            chosen_score=None,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
        )


@dataclass
class HeuristicV2BotController:
    """Two-ply quantum search bot with timed and unlimited modes.

    With a move-time deadline, scores root actions by expected static value over
    exact Bernoulli outcomes, keeps up to ``max_root_candidates``, and evaluates
    up to ``max_reply_candidates`` opponent replies per root outcome. Without a
    deadline, runs the strict full-width 2-ply maximin search over ``score_position``.
    """

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None
    max_root_candidates: int = 12
    max_reply_candidates: int = 10
    search_depth: int = 3
    max_deepening_candidates: int = 3
    max_counter_candidates: int = 4

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self._last_action: Optional[BotAction] = None

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        deadline = deadline_at_monotonic
        if deadline is None and self.max_move_time_ms is not None and self.max_move_time_ms > 0:
            deadline = start + (self.max_move_time_ms / 1000.0)

        with engine.board.occupancy_index():
            ordered_actions = sorted(
                legal_actions,
                key=lambda action: (
                    self._root_priority(engine, action),
                    action.short_label(),
                ),
                reverse=True,
            )

        opponent = opponent_color(self.color)
        if deadline is None:
            return self._choose_action_unlimited(
                engine,
                legal_actions,
                ordered_actions,
                opponent,
                start,
            )
        return self._choose_action_timed(
            engine,
            legal_actions,
            ordered_actions,
            opponent,
            start,
            deadline,
        )

    def _choose_action_unlimited(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        ordered_actions: list[BotAction],
        opponent: Color,
        start: float,
    ) -> BotDecision:
        best_action = ordered_actions[0]
        best_score = float("-inf")
        root_evaluated = 0
        total_replies_evaluated = 0
        incomplete_reply_sets = 0

        for action in ordered_actions:
            candidate_score, replies_evaluated, fully_evaluated = self._two_ply_score(
                engine,
                action,
                opponent,
                None,
            )
            root_evaluated += 1
            total_replies_evaluated += replies_evaluated
            if not fully_evaluated:
                incomplete_reply_sets += 1

            if candidate_score > best_score:
                best_score = candidate_score
                best_action = action
            elif abs(candidate_score - best_score) <= 1e-9 and action.short_label() < best_action.short_label():
                best_action = action

        self._last_action = best_action
        return BotDecision(
            action=best_action,
            chosen_score=best_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "depth": 2,
                "search_mode": "maximin_2ply",
                "root_scored": root_evaluated,
                "root_considered": len(ordered_actions),
                "replies_evaluated": total_replies_evaluated,
                "incomplete_reply_sets": incomplete_reply_sets,
                "deadline_hit": False,
                "opponent": opponent.value,
            },
        )

    def _choose_action_timed(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        ordered_actions: list[BotAction],
        opponent: Color,
        start: float,
        deadline: float,
    ) -> BotDecision:
        # Leave a small buffer so the last reply or enumeration check finishes near the limit.
        remaining = deadline - start
        reserve = min(0.010, remaining * 0.05) if remaining > 0.0 else 0.0
        search_deadline = deadline - reserve

        static_scored: list[tuple[float, BotAction, list[tuple[float, QuantumChessEngine]]]] = []
        deadline_hit = False

        for action in ordered_actions:
            if time.perf_counter() >= search_deadline:
                deadline_hit = True
                break
            outcomes = exact_action_outcomes(
                engine,
                action,
                deadline_at_monotonic=search_deadline,
            )
            if outcomes is None:
                deadline_hit = True
                break
            if not outcomes:
                continue
            expected_static = sum(
                probability * self._step1_static_score(outcome_engine, opponent)
                for probability, outcome_engine in outcomes
            )
            static_scored.append((expected_static, action, outcomes))

        if not static_scored:
            chosen_action = ordered_actions[0]
            self._last_action = chosen_action
            return BotDecision(
                action=chosen_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "timeout_fallback": True,
                    "depth": 2,
                    "search_mode": "maximin_2ply",
                    "root_scored": 0,
                    "root_considered": 0,
                    "replies_evaluated": 0,
                    "incomplete_reply_sets": 0,
                    "deadline_hit": True,
                    "opponent": opponent.value,
                },
            )

        static_scored.sort(
            key=lambda item: (
                -round(item[0], 9),
                -self._anti_repetition_adjustment(item[1]),
                item[1].short_label(),
            )
        )
        root_limit = max(1, self.max_root_candidates)
        reply_limit = max(1, self.max_reply_candidates)
        candidates = static_scored[:root_limit]

        best_action = candidates[0][1]
        best_score = float("-inf")
        root_scored = 0
        total_replies_evaluated = 0
        incomplete_reply_sets = 0

        for _, action, root_outcomes in candidates:
            if time.perf_counter() >= search_deadline:
                deadline_hit = True
                break

            candidate_score, replies_evaluated, fully_evaluated = self._two_ply_expected_score(
                root_outcomes,
                opponent,
                reply_limit,
                search_deadline,
            )
            total_replies_evaluated += replies_evaluated
            if not fully_evaluated:
                incomplete_reply_sets += 1
                deadline_hit = True
                break

            candidate_score += self._anti_repetition_adjustment(action)
            root_scored += 1
            if candidate_score > best_score:
                best_score = candidate_score
                best_action = action
            elif (
                abs(candidate_score - best_score) <= 1e-9
                and action.short_label() < best_action.short_label()
            ):
                best_action = action

        if root_scored == 0:
            best_action = candidates[0][1]
            chosen_score: Optional[float] = None
        elif (
            deadline_hit
            and root_scored < len(candidates)
            and best_score < -50000.0
            and candidates[root_scored][0] > best_score + 5000.0
        ):
            # Avoid returning a searched king-loss root when time expired before checking
            # unsearched candidates whose step-1 score does not share that king-loss risk.
            best_action = candidates[root_scored][1]
            chosen_score = None
        else:
            chosen_score = best_score

        self._last_action = best_action
        return BotDecision(
            action=best_action,
            chosen_score=chosen_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "depth": 2,
                "search_mode": "maximin_2ply",
                "root_scored": root_scored,
                "root_considered": len(candidates),
                "replies_evaluated": total_replies_evaluated,
                "incomplete_reply_sets": incomplete_reply_sets,
                "deadline_hit": deadline_hit,
                "opponent": opponent.value,
            },
        )

    def _fast_static_score(self, engine: QuantumChessEngine, opponent: Color) -> float:
        board = engine.board
        if board.winner == self.color:
            return 100000.0
        if board.winner == opponent:
            return -100000.0
        material_delta = expected_material(board, self.color) - expected_material(board, opponent)
        center_delta = center_control_score(board, self.color) - center_control_score(board, opponent)
        return (_MATERIAL_WEIGHT * material_delta) + (1.8 * center_delta)

    def _step1_static_score(self, engine: QuantumChessEngine, opponent: Color) -> float:
        score = self._fast_static_score(engine, opponent)
        if engine.board.winner is not None:
            return score
        risk = self._king_capture_risk(engine.board, opponent)
        if risk > 0.0:
            score -= 100000.0 * risk
        promo_loss = self._promotion_threat(engine.board, opponent)
        if promo_loss > 0.0:
            score -= promo_loss
        return score

    def _promotion_threat(self, board: QuantumBoard, opponent: Color) -> float:
        """Largest expected static-score loss from one immediate opponent pawn promotion."""
        pre_promo_row = 1 if opponent == Color.WHITE else 6
        promo_row = 0 if opponent == Color.WHITE else 7

        candidates: list[tuple[Position, float, float]] = []
        for piece in board.pieces.values():
            if piece.color != opponent or piece.piece_type != PieceType.PAWN or piece.is_eliminated():
                continue
            for square, prob in piece.branches.items():
                if square.row == pre_promo_row and prob > EPSILON:
                    candidates.append((square, prob, piece.existence_probability()))

        if not candidates:
            return 0.0

        promo_gain = PIECE_VALUES[PieceType.QUEEN] - PIECE_VALUES[PieceType.PAWN]
        max_loss = 0.0

        with board.occupancy_index():
            for src, src_prob, total_prob in candidates:
                # Straight push requires a completely empty target square in the engine
                # (`board.occupied`), and `_auto_promote_if_needed` promotes the entire
                # pawn to a queen without observing the moving branch.
                ahead = Position(promo_row, src.col)
                if not board.occupied(ahead):
                    straight_loss = total_prob * _MATERIAL_WEIGHT * promo_gain
                    if straight_loss > max_loss:
                        max_loss = straight_loss

                # Diagonal promotion capture observes attacker (src_prob) and defender
                # (def_prob), promoting to a queen only when both succeed.
                for dc in (-1, 1):
                    diag_col = src.col + dc
                    if diag_col < 0 or diag_col > 7:
                        continue
                    diag = Position(promo_row, diag_col)
                    for defender, def_prob in board.pieces_at(diag):
                        if (
                            defender.color != self.color
                            or defender.piece_type == PieceType.KING
                            or def_prob <= EPSILON
                        ):
                            continue
                        capture_loss = (
                            src_prob
                            * def_prob
                            * _MATERIAL_WEIGHT
                            * (promo_gain + PIECE_VALUES[defender.piece_type])
                        )
                        if capture_loss > max_loss:
                            max_loss = capture_loss

        return max_loss

    def _king_capture_risk(self, board: QuantumBoard, opponent: Color) -> float:
        """Largest single-capture probability that `opponent` can take our king."""
        king_branches: list[tuple[str, Position, float]] = []
        opponent_pieces = []
        for piece in board.pieces.values():
            if piece.is_eliminated():
                continue
            if piece.color == self.color:
                if piece.piece_type == PieceType.KING:
                    for square, prob in piece.branches.items():
                        if prob > EPSILON:
                            king_branches.append((piece.piece_id, square, prob))
            elif piece.color == opponent:
                opponent_pieces.append(piece)

        if not king_branches or not opponent_pieces:
            return 0.0

        pawn_dir = -1 if opponent == Color.WHITE else 1
        max_risk = 0.0
        sliding_checks: list[tuple[str, str, Position, Position, float]] = []

        for attacker in opponent_pieces:
            ptype = attacker.piece_type
            for src, src_prob in attacker.branches.items():
                if src_prob <= EPSILON:
                    continue
                src_row = src.row
                src_col = src.col
                for king_id, king_sq, king_prob in king_branches:
                    base_chance = src_prob * king_prob
                    if base_chance <= max_risk:
                        continue
                    dr = king_sq.row - src_row
                    dc = king_sq.col - src_col
                    if dr == 0 and dc == 0:
                        continue

                    if ptype == PieceType.PAWN:
                        if dr != pawn_dir or (dc != 1 and dc != -1):
                            continue
                    elif ptype == PieceType.KNIGHT:
                        ar = -dr if dr < 0 else dr
                        ac = -dc if dc < 0 else dc
                        if not ((ar == 1 and ac == 2) or (ar == 2 and ac == 1)):
                            continue
                    elif ptype == PieceType.KING:
                        if dr < -1 or dr > 1 or dc < -1 or dc > 1:
                            continue
                    elif ptype == PieceType.BISHOP:
                        ar = -dr if dr < 0 else dr
                        ac = -dc if dc < 0 else dc
                        if ar != ac:
                            continue
                    elif ptype == PieceType.ROOK:
                        if dr != 0 and dc != 0:
                            continue
                    elif ptype == PieceType.QUEEN:
                        if dr != 0 and dc != 0:
                            ar = -dr if dr < 0 else dr
                            ac = -dc if dc < 0 else dc
                            if ar != ac:
                                continue
                    else:
                        continue

                    if not is_valid_geometry(attacker, src, king_sq, capture=True):
                        continue

                    if not is_sliding_piece(ptype) or (-1 <= dr <= 1 and -1 <= dc <= 1):
                        max_risk = base_chance
                        if max_risk >= 1.0 - EPSILON:
                            return 1.0
                    else:
                        sliding_checks.append((attacker.piece_id, king_id, src, king_sq, base_chance))

        if not sliding_checks or max_risk >= 1.0 - EPSILON:
            return max_risk

        with board.occupancy_index():
            for attacker_id, king_id, src, king_sq, base_chance in sliding_checks:
                if base_chance <= max_risk:
                    continue
                totals_by_piece: dict[str, float] = {}
                blocked = False
                for path_square in squares_between(src, king_sq):
                    for blocker, prob in board.pieces_at(path_square):
                        blocker_id = blocker.piece_id
                        # Attacker's own branches never block; king's own other branches on the
                        # path cancel out upon absent-observation normalization.
                        if blocker_id == attacker_id or blocker_id == king_id:
                            continue
                        if prob <= EPSILON:
                            continue
                        total_q = totals_by_piece.get(blocker_id, 0.0) + prob
                        if total_q >= 1.0 - EPSILON:
                            blocked = True
                            break
                        totals_by_piece[blocker_id] = total_q
                    if blocked:
                        break
                if blocked:
                    continue

                clear_prob = 1.0
                for total_q in totals_by_piece.values():
                    clear_prob *= 1.0 - total_q
                if clear_prob <= EPSILON:
                    continue

                chance = base_chance * clear_prob
                if chance > max_risk:
                    max_risk = chance
                    if max_risk >= 1.0 - EPSILON:
                        return 1.0

        return max_risk

    def _two_ply_expected_score(
        self,
        root_outcomes: list[tuple[float, QuantumChessEngine]],
        opponent: Color,
        reply_limit: int,
        search_deadline: float,
    ) -> tuple[float, int, bool]:
        expected_score = 0.0
        replies_evaluated = 0

        for outcome_prob, root_engine in root_outcomes:
            if time.perf_counter() >= search_deadline:
                return (0.0, replies_evaluated, False)

            if root_engine.board.winner is not None:
                expected_score += outcome_prob * self._fast_static_score(root_engine, opponent)
                continue

            reply_actions = enumerate_legal_actions(
                root_engine,
                color=opponent,
                deadline_at_monotonic=search_deadline,
            )
            if time.perf_counter() >= search_deadline:
                return (0.0, replies_evaluated, False)

            if not reply_actions:
                expected_score += outcome_prob * self._fast_static_score(root_engine, opponent)
                continue

            with root_engine.board.occupancy_index():
                reply_actions.sort(
                    key=lambda reply: (
                        self._reply_priority(root_engine, reply, opponent)
                        + self._promotion_priority_bonus(root_engine, reply),
                        reply.short_label(),
                    ),
                    reverse=True,
                )

            worst_reply_score = float("inf")
            successful_replies = 0

            for reply in reply_actions[:reply_limit]:
                if time.perf_counter() >= search_deadline:
                    return (0.0, replies_evaluated, False)

                reply_outcomes = exact_action_outcomes(
                    root_engine,
                    reply,
                    deadline_at_monotonic=search_deadline,
                )
                if reply_outcomes is None:
                    return (0.0, replies_evaluated, False)
                if not reply_outcomes:
                    continue

                reply_score = sum(
                    reply_prob * self._fast_static_score(reply_engine, opponent)
                    for reply_prob, reply_engine in reply_outcomes
                )
                if reply_score < worst_reply_score:
                    worst_reply_score = reply_score
                replies_evaluated += 1
                successful_replies += 1

            if successful_replies == 0:
                outcome_score = self._fast_static_score(root_engine, opponent)
            else:
                outcome_score = worst_reply_score
            expected_score += outcome_prob * outcome_score

        return (expected_score, replies_evaluated, True)

    def _two_ply_score(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
        opponent: Color,
        deadline_at_monotonic: Optional[float],
    ) -> tuple[float, int, bool]:
        eval_seed = self._rng.randrange(2**32)
        root_engine = engine.clone_for_simulation(RandomBernoulliSampler(seed=eval_seed))
        root_outcome = apply_action(root_engine, action)
        if not root_outcome.success:
            return (-100000.0, 0, True)

        root_score = score_position(root_engine, self.color)

        if root_engine.board.winner is not None:
            return (root_score, 0, True)

        reply_actions = enumerate_legal_actions(
            root_engine,
            color=opponent,
            deadline_at_monotonic=deadline_at_monotonic,
        )
        if not reply_actions:
            return (root_score, 0, True)

        reply_actions.sort(
            key=lambda reply: (
                self._reply_priority(root_engine, reply, opponent),
                reply.short_label(),
            ),
            reverse=True,
        )

        worst_reply_score = float("inf")
        replies_evaluated = 0
        fully_evaluated = True

        for reply in reply_actions:
            if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic:
                fully_evaluated = False
                break

            reply_seed = self._rng.randrange(2**32)
            reply_engine = root_engine.clone_for_simulation(RandomBernoulliSampler(seed=reply_seed))
            reply_outcome = apply_action(reply_engine, reply)
            if not reply_outcome.success:
                continue

            reply_score = score_position(reply_engine, self.color)

            worst_reply_score = min(worst_reply_score, reply_score)
            replies_evaluated += 1

        if worst_reply_score == float("inf"):
            if not fully_evaluated:
                return (-100000.0, replies_evaluated, False)
            return (root_score, replies_evaluated, True)

        return (worst_reply_score, replies_evaluated, fully_evaluated)

    def _reply_priority(self, engine: QuantumChessEngine, action: BotAction, actor_color: Color) -> float:
        priority = expected_capture_value(engine, action, actor_color)
        if action.is_capture:
            priority += 0.8
        if action.action_kind == ActionKind.SPLIT:
            priority += 0.02
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.01
        return priority

    def _promotion_priority_bonus(self, engine: QuantumChessEngine, action: BotAction) -> float:
        if action.action_kind != ActionKind.REGULAR:
            return 0.0
        piece = engine.board.get_piece(action.piece_id)
        if piece is None or piece.piece_type != PieceType.PAWN:
            return 0.0
        promotion_row = 0 if piece.color == Color.WHITE else 7
        return 12.0 if action.target.row == promotion_row else 0.0

    def _root_priority(self, engine: QuantumChessEngine, action: BotAction) -> float:
        priority = expected_capture_value(engine, action, self.color)
        if action.is_capture:
            priority += 0.8
        priority += self._promotion_priority_bonus(engine, action)

        if action.action_kind == ActionKind.SPLIT:
            priority += 0.02
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.01
        priority += self._anti_repetition_adjustment(action)
        return priority

    def _anti_repetition_adjustment(self, action: BotAction) -> float:
        previous = self._last_action
        if previous is None:
            return 0.0
        if action.action_kind != ActionKind.REGULAR or previous.action_kind != ActionKind.REGULAR:
            return 0.0
        if action.is_capture or previous.is_capture:
            return 0.0
        if action.piece_id != previous.piece_id:
            return 0.0
        if action.source == previous.target and action.target == previous.source:
            return -1.8
        return 0.0


PRIMARY_BOT_KEY = "heuristic_v2"
PUBLIC_BOT_KEYS = [PRIMARY_BOT_KEY, "simple_minimax_v1"]


CONTROLLER_CATALOG: dict[str, ControllerDefinition] = {
    "human": ControllerDefinition(key="human", label="Human", kind="human"),
    "random_v1": ControllerDefinition(
        key="random_v1",
        label="Random Bot",
        kind="bot",
        strategy_name="random_v1",
        version="v1",
    ),
    "heuristic_v2": ControllerDefinition(
        key="heuristic_v2",
        label="Heuristic Bot v2",
        kind="bot",
        strategy_name="heuristic_v2",
        version="v3",
    ),
    "simple_minimax_v1": ControllerDefinition(
        key="simple_minimax_v1",
        label="SplitMind",
        kind="bot",
        strategy_name="simple_minimax_v1",
        version="v2",
    ),
}

CONTROLLER_ORDER = ["human", PRIMARY_BOT_KEY, "simple_minimax_v1"]
BOT_CATALOG = {
    key: definition
    for key, definition in CONTROLLER_CATALOG.items()
    if definition.kind == "bot"
}


def build_controller(
    key: str,
    color: Color,
    *,
    seed: Optional[int] = None,
    move_time_limit_ms: Optional[int] = None,
    human_name: Optional[str] = None,
) -> Controller:
    """Instantiate a controller from the shared catalog."""
    logger.debug("[INIT] build_controller key=%r color=%s move_time_limit_ms=%s", key, color.value, move_time_limit_ms)
    definition = CONTROLLER_CATALOG[key]
    if definition.kind == "human":
        return HumanController(
            color=color,
            agent_identity=AgentIdentity(
                name=human_name or ("Player 1" if color == Color.WHITE else "Player 2"),
                kind="human",
            ),
        )

    version = definition.version
    if move_time_limit_ms is not None and move_time_limit_ms > 0:
        # Results at different time limits are not comparable, so each limit is its own agent.
        version = f"{version}/{move_time_limit_ms}ms"
    agent_identity = AgentIdentity(
        name=definition.label,
        kind="bot",
        strategy_name=definition.strategy_name,
        version=version,
        config_json={
            "seeded": seed is not None,
            "move_time_limit_ms": move_time_limit_ms,
        },
    )
    if key == "random_v1":
        return RandomBotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    if key == "heuristic_v2":
        return HeuristicV2BotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    if key == "simple_minimax_v1":
        return SplitMindBotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    raise KeyError(f"Unknown controller key: {key}")


def controller_label(key: str) -> str:
    """Return the user-facing label for one controller key."""
    return CONTROLLER_CATALOG[key].label


def automated_controller_keys() -> list[str]:
    """Return the public controller keys that can drive automated matches."""
    return list(PUBLIC_BOT_KEYS)
