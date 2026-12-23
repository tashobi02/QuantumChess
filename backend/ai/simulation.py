"""Simulation runner and match analytics for quantum AI games."""

from __future__ import annotations

import inspect
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Optional

from backend.ai.actions import apply_action, enumerate_legal_actions, is_legal_action
from backend.ai.controllers import build_controller
from backend.ai.evaluation import (
    expected_material,
    king_existence_probability,
    live_branch_count,
    repetition_key,
)
from backend.ai.models import (
    ActionKind,
    BotAction,
    BotDecision,
    MatchActionRecord,
    MatchConfig,
    MatchResult,
    SideMetricsSummary,
)
from backend.quantum import MoveOutcome, QuantumChessEngine, RandomBernoulliSampler
from backend.replay_state import serialize_quantum_board
from backend.state import Color

_MOVE_DEBUG = False     # set True to print move/legality traces for validation debugging
_RUNTIME_DEBUG = False  # set True to log controller identity before every bot move

# SQLite stores integers as signed 64-bit; a larger seed would fail only when saving.
SEED_MIN, SEED_MAX = -(2**63), 2**63 - 1
SEED_RANGE_MESSAGE = f"seed must be between {SEED_MIN} and {SEED_MAX}"


@dataclass(frozen=True)
class PreparedBotTurn:
    """Isolated inputs prepared on the owner thread for one worker bot search."""

    color: Color
    controller: Any
    engine: QuantumChessEngine
    legal_actions: tuple[BotAction, ...]
    move_time_limit_ms: Optional[int]
    accepts_deadline: bool
    ply_number: int
    move_number: int
    move_log_length: int
    position_key: str
    _runner_token: object = field(repr=False, compare=False)


class SimulationRunner:
    """Run and track one quantum match for bots and/or humans."""

    def __init__(
        self,
        match_config: MatchConfig,
        *,
        engine: Optional[QuantumChessEngine] = None,
    ) -> None:
        self.config = match_config
        self.seed = match_config.seed if match_config.seed is not None else random.SystemRandom().randrange(2**32)
        if not SEED_MIN <= self.seed <= SEED_MAX:
            raise ValueError(SEED_RANGE_MESSAGE)
        seed_rng = random.Random(self.seed)
        self._engine_seed = seed_rng.randrange(2**32)
        self._white_seed = seed_rng.randrange(2**32)
        self._black_seed = seed_rng.randrange(2**32)
        self._clone_seed_rng = random.Random(seed_rng.randrange(2**32))

        self.engine = engine or QuantumChessEngine(
            sampler=RandomBernoulliSampler(seed=self._engine_seed),
        )
        self.white_controller = build_controller(
            self.config.white_controller_key,
            Color.WHITE,
            seed=self._white_seed,
            move_time_limit_ms=self.config.move_time_limit_ms,
            human_name=self.config.white_name,
        )
        self.black_controller = build_controller(
            self.config.black_controller_key,
            Color.BLACK,
            seed=self._black_seed,
            move_time_limit_ms=self.config.move_time_limit_ms,
            human_name=self.config.black_name,
        )
        self.white_summary = SideMetricsSummary(
            agent=self.white_controller.agent_identity,
            color=Color.WHITE,
        )
        self.black_summary = SideMetricsSummary(
            agent=self.black_controller.agent_identity,
            color=Color.BLACK,
        )
        self._initialize_side_baselines()

        self.action_records: list[MatchActionRecord] = []
        self.result: Optional[MatchResult] = None
        self._result_persisted = False
        self._started_at = time.perf_counter()
        self._repetition_counts: dict[str, int] = defaultdict(int)
        self._runner_token = object()
        self._pending_legal_actions: Optional[list[BotAction]] = None
        self._pending_prepared: Optional[PreparedBotTurn] = None
        # Keyed by id() because dataclass controllers are unhashable; the value keeps the id alive.
        self._deadline_support: dict[int, tuple[object, bool]] = {}
        self._observe_position()

    @property
    def match_finished(self) -> bool:
        """True once a final match result has been produced."""
        return self.result is not None

    @property
    def current_controller(self):
        """Return the controller for the side to move."""
        return self.white_controller if self.engine.board.turn == Color.WHITE else self.black_controller

    def _initialize_side_baselines(self) -> None:
        for color, summary in (
            (Color.WHITE, self.white_summary),
            (Color.BLACK, self.black_summary),
        ):
            summary.initial_expected_material = expected_material(self.engine.board, color)
            summary.final_expected_material = summary.initial_expected_material
            summary.initial_king_existence = king_existence_probability(self.engine.board, color)
            summary.final_king_existence = summary.initial_king_existence

    def _summary_for(self, color: Color) -> SideMetricsSummary:
        return self.white_summary if color == Color.WHITE else self.black_summary

    def summary_for(self, color: Color) -> SideMetricsSummary:
        """Return one side's aggregated metrics summary."""
        return self._summary_for(color)

    def _observe_position(self) -> int:
        key = repetition_key(self.engine.board)
        self._repetition_counts[key] += 1
        return self._repetition_counts[key]

    def available_actions(
        self,
        *,
        deadline_at_monotonic: Optional[float] = None,
        max_actions: Optional[int] = None,
    ) -> list[BotAction]:
        """Return all legal actions for the side to move."""
        return enumerate_legal_actions(
            self.engine,
            deadline_at_monotonic=deadline_at_monotonic,
            max_actions=max_actions,
        )

    @staticmethod
    def _deadline_from_limit_ms(limit_ms: Optional[int]) -> Optional[float]:
        if limit_ms is None or limit_ms <= 0:
            return None
        return time.perf_counter() + (limit_ms / 1000.0)

    def _turn_deadline(self) -> Optional[float]:
        return self._deadline_from_limit_ms(self.config.move_time_limit_ms)

    def _accepts_deadline(self, controller) -> bool:
        """Check once per controller whether it takes the move deadline."""
        cached = self._deadline_support.get(id(controller))
        if cached is None:
            parameters = inspect.signature(controller.choose_action).parameters
            accepts = "deadline_at_monotonic" in parameters or any(
                parameter.kind == parameter.VAR_KEYWORD for parameter in parameters.values()
            )
            cached = self._deadline_support[id(controller)] = (controller, accepts)
        return cached[1]

    def _is_prepared_current(self, prepared: PreparedBotTurn) -> bool:
        if prepared._runner_token is not self._runner_token:
            return False
        if self.match_finished or self.engine.board.winner is not None:
            return False
        if len(self.action_records) != prepared.ply_number:
            return False
        if self.engine.board.turn != prepared.color:
            return False
        if self.engine.board.move_number != prepared.move_number:
            return False
        if len(self.engine.board.move_log) != prepared.move_log_length:
            return False
        if self.controller_for(prepared.color) is not prepared.controller:
            return False
        return repetition_key(self.engine.board) == prepared.position_key

    def _is_action_currently_legal(self, action: BotAction) -> bool:
        with self.engine.board.occupancy_index():
            if action.action_kind == ActionKind.REGULAR:
                regular = self.engine.legal_regular_targets(action.piece_id, action.source)
                targets = regular["captures"] if action.is_capture else regular["moves"]
                return action.target in targets
            if action.action_kind == ActionKind.SPLIT and action.secondary is not None:
                first_targets = self.engine.legal_split_targets(action.piece_id, action.source)
                if action.target not in first_targets:
                    return False
                second_targets = self.engine.legal_split_second_targets(
                    action.piece_id,
                    action.source,
                    action.target,
                    first_targets=first_targets,
                )
                return action.secondary in second_targets
            if action.action_kind == ActionKind.MERGE and action.secondary is not None:
                second_sources = self.engine.legal_merge_second_sources(
                    action.piece_id,
                    action.source,
                )
                if action.secondary not in second_sources:
                    return False
                merge_targets = self.engine.legal_merge_targets(
                    action.piece_id,
                    action.source,
                    action.secondary,
                )
                return action.target in merge_targets
        return False

    def prepare_bot_turn(self) -> Optional[PreparedBotTurn]:
        """List legal actions and clone the engine for one bot turn.

        Must run on the owner/GUI thread before starting a worker thread.
        """
        if self.match_finished:
            return None

        current_color = self.engine.board.turn
        controller = self.controller_for(current_color)
        if controller.agent_identity.kind != "bot":
            raise RuntimeError("Active side is not automated.")

        if self.engine.board.winner is not None:
            self._finalize_result(
                winner=self.engine.board.winner,
                result_type="king_existence_zero",
            )
            return None

        legal_actions = self.available_actions()
        if not legal_actions:
            self._finalize_draw("no_legal_action")
            return None

        if _RUNTIME_DEBUG:
            print(f"[RUNTIME] Controller type : {type(controller).__name__}")
            print(f"[RUNTIME] Bot name        : {controller.agent_identity.name}")
            print(f"[RUNTIME] Strategy        : {controller.agent_identity.strategy_name}")
            print(f"[RUNTIME] Turn color      : {current_color.value}")
            print(f"[RUNTIME] Legal actions   : {len(legal_actions)}")

        clone_seed = self._clone_seed_rng.randrange(2**32)
        cloned_engine = self.engine.clone_for_simulation(
            RandomBernoulliSampler(seed=clone_seed),
        )
        return PreparedBotTurn(
            color=current_color,
            controller=controller,
            engine=cloned_engine,
            legal_actions=tuple(legal_actions),
            move_time_limit_ms=self.config.move_time_limit_ms,
            accepts_deadline=self._accepts_deadline(controller),
            ply_number=len(self.action_records),
            move_number=self.engine.board.move_number,
            move_log_length=len(self.engine.board.move_log),
            position_key=repetition_key(self.engine.board),
            _runner_token=self._runner_token,
        )

    @staticmethod
    def think_bot_turn(prepared: PreparedBotTurn) -> BotDecision:
        """Choose one bot decision on the prepared clone using a fresh deadline.

        Safe to run in a worker thread; never accesses the live runner, engine, or database.
        """
        deadline = SimulationRunner._deadline_from_limit_ms(prepared.move_time_limit_ms)
        legal_actions = list(prepared.legal_actions)
        if prepared.accepts_deadline:
            return prepared.controller.choose_action(
                prepared.engine,
                legal_actions,
                deadline_at_monotonic=deadline,
            )
        # Older custom controllers implement choose_action(engine, legal_actions).
        return prepared.controller.choose_action(prepared.engine, legal_actions)

    def accept_bot_turn(self, prepared: PreparedBotTurn, decision: BotDecision) -> MoveOutcome:
        """Verify freshness and live legality, then apply one bot decision.

        Must run on the owner/GUI thread; refuses stale or illegal decisions without changing the match.
        """
        if not self._is_prepared_current(prepared):
            return MoveOutcome(False, "Refused stale bot decision for an older position.")

        if decision.action not in prepared.legal_actions or not self._is_action_currently_legal(
            decision.action
        ):
            return MoveOutcome(
                False,
                f"Refused bot action that is no longer legal: {decision.action.short_label()}",
            )

        return self.apply_action(
            decision.action,
            decision=decision,
            precomputed_legal_actions=list(prepared.legal_actions),
        )

    def choose_action_for_current_turn(self) -> Optional[BotDecision]:
        """Choose one action for the active bot using the configured move-time budget."""
        self._pending_legal_actions = None
        self._pending_prepared = None
        prepared = self.prepare_bot_turn()
        if prepared is None:
            return None

        decision = self.think_bot_turn(prepared)
        if decision.action not in prepared.legal_actions:
            self._finalize_illegal_action(prepared.color)
            return None

        self._pending_legal_actions = list(prepared.legal_actions)
        self._pending_prepared = prepared
        return decision

    def apply_chosen_decision(self, decision: BotDecision):
        """Apply a previously selected bot decision using cached legal actions."""
        prepared = self._pending_prepared
        self._pending_prepared = None
        if prepared is not None:
            self._pending_legal_actions = None
            return self.accept_bot_turn(prepared, decision)
        return self.apply_action(
            decision.action,
            decision=decision,
            precomputed_legal_actions=self._pending_legal_actions,
        )

    def controller_for(self, color: Color):
        """Return the side controller by color."""
        return self.white_controller if color == Color.WHITE else self.black_controller

    def apply_action(
        self,
        action: BotAction,
        *,
        decision: Optional[BotDecision] = None,
        precomputed_legal_actions: Optional[list[BotAction]] = None,
    ):
        """Apply one legal action and update analytics state."""
        if self.match_finished:
            return self.result

        current_color = self.engine.board.turn
        legal_actions = precomputed_legal_actions if precomputed_legal_actions is not None else self.available_actions()
        self._pending_legal_actions = None
        self._pending_prepared = None
        if not legal_actions:
            self._finalize_draw("no_legal_action")
            return self.result

        _action_is_legal = action in legal_actions
        if _MOVE_DEBUG:
            print(f"[MOVE] {action.short_label()} | player={current_color.value} | legal={_action_is_legal}")

        if not _action_is_legal:
            if self.controller_for(current_color).agent_identity.kind == "bot":
                self._finalize_illegal_action(current_color)
                return self.result
            return MoveOutcome(False, f"Illegal move: {action.short_label()}")

        summary = self._summary_for(current_color)
        summary.turns += 1
        summary.actions_total += 1
        summary.legal_action_total += len(legal_actions)
        summary.live_branch_total += live_branch_count(self.engine.board, current_color)
        summary.expected_material_total += expected_material(self.engine.board, current_color)
        summary.king_existence_total += king_existence_probability(self.engine.board, current_color)

        if action.action_kind == ActionKind.REGULAR:
            summary.regular_actions += 1
        elif action.action_kind == ActionKind.SPLIT:
            summary.split_actions += 1
        else:
            summary.merge_actions += 1

        if action.is_capture:
            summary.capture_attempts += 1

        decision_time_ms = decision.decision_time_ms if decision is not None else 0.0
        chosen_score = decision.chosen_score if decision is not None else None
        summary.decision_time_total_ms += decision_time_ms

        outcome = apply_action(self.engine, action)
        if hasattr(outcome, "success") and not outcome.success:
            if self.controller_for(current_color).agent_identity.kind == "bot":
                self._finalize_illegal_action(current_color)
            return outcome

        if outcome.capture_succeeded:
            summary.capture_successes += 1
        if outcome.promoted_piece_id:
            summary.promotions += 1

        notation = self.engine.board.move_log[-1] if self.engine.board.move_log else action.short_label()
        self.action_records.append(
            MatchActionRecord(
                ply_number=len(self.action_records) + 1,
                color=current_color,
                action=action,
                notation=notation,
                message=outcome.message,
                capture_succeeded=outcome.capture_succeeded,
                promoted_piece_id=outcome.promoted_piece_id,
                decision_time_ms=decision_time_ms,
                chosen_score=chosen_score,
                events=list(outcome.events),
                board_state=serialize_quantum_board(self.engine.board),
            )
        )
        self._refresh_final_metrics()
        self._finalize_if_needed()
        return outcome

    def step(self) -> MatchResult:
        """Advance the match by one automated turn."""
        if self.match_finished:
            return self.result

        current_color = self.engine.board.turn
        controller = self.controller_for(current_color)
        if controller.agent_identity.kind != "bot":
            raise RuntimeError("step() is only valid when the active side is automated.")

        decision = self.choose_action_for_current_turn()
        if decision is None:
            return self.result

        self.apply_chosen_decision(decision)
        return self.result if self.result is not None else self.build_result("in_progress")

    def run(self) -> MatchResult:
        """Run a fully automated match until it finishes."""
        while not self.match_finished:
            if self.current_controller.agent_identity.kind != "bot":
                raise RuntimeError("run() requires both sides to be automated.")
            self.step()
        return self.result

    def refresh_state(self) -> Optional[MatchResult]:
        """Finalize the match if the current board state already implies an ending."""
        if self.match_finished:
            return self.result
        if self.engine.board.winner is not None:
            self._finalize_result(
                winner=self.engine.board.winner,
                result_type="king_existence_zero",
            )
        elif not self.available_actions():
            self._finalize_draw("no_legal_action")
        return self.result

    def finalize_aborted(self) -> MatchResult:
        """Abort the current match and finalize its analytics payload."""
        if self.result is None:
            self._finalize_result(winner=None, result_type="aborted")
        return self.result

    def build_result(self, result_type: str) -> MatchResult:
        """Build a snapshot result without mutating the runner's final state."""
        self._refresh_final_metrics()
        return MatchResult(
            seed=self.seed,
            mode=self.config.mode,
            white_agent=self.white_summary.agent,
            black_agent=self.black_summary.agent,
            white_summary=self.white_summary,
            black_summary=self.black_summary,
            action_records=list(self.action_records),
            winner=self.engine.board.winner,
            result_type=result_type,
            full_moves=(len(self.action_records) + 1) // 2,
            total_plies=len(self.action_records),
            duration_seconds=max(0, int(time.perf_counter() - self._started_at)),
            final_board_state=serialize_quantum_board(self.engine.board),
            notes=self.config.notes,
        )

    def _refresh_final_metrics(self) -> None:
        for color, summary in (
            (Color.WHITE, self.white_summary),
            (Color.BLACK, self.black_summary),
        ):
            summary.final_expected_material = expected_material(self.engine.board, color)
            summary.final_king_existence = king_existence_probability(self.engine.board, color)

    def _finalize_if_needed(self) -> None:
        if self.match_finished:
            return

        if self.engine.board.winner is not None:
            self._finalize_result(
                winner=self.engine.board.winner,
                result_type="king_existence_zero",
            )
            return

        if self._observe_position() >= 3:
            self._finalize_draw("threefold_repetition")
            return

        if max(0, self.engine.board.move_number - 1) >= self.config.max_full_moves:
            self._finalize_draw("max_full_moves")

    def _finalize_draw(self, result_type: str) -> None:
        self._finalize_result(winner=None, result_type=result_type)

    def _finalize_illegal_action(self, offending_color: Color) -> None:
        winner = Color.BLACK if offending_color == Color.WHITE else Color.WHITE
        self._finalize_result(winner=winner, result_type="illegal_action")

    def _finalize_result(self, *, winner: Optional[Color], result_type: str) -> None:
        self._refresh_final_metrics()
        self.white_summary.won = winner == Color.WHITE
        self.white_summary.lost = winner == Color.BLACK
        self.white_summary.drawn = winner is None
        self.black_summary.won = winner == Color.BLACK
        self.black_summary.lost = winner == Color.WHITE
        self.black_summary.drawn = winner is None
        self.result = MatchResult(
            seed=self.seed,
            mode=self.config.mode,
            white_agent=self.white_summary.agent,
            black_agent=self.black_summary.agent,
            white_summary=self.white_summary,
            black_summary=self.black_summary,
            action_records=list(self.action_records),
            winner=winner,
            result_type=result_type,
            full_moves=(len(self.action_records) + 1) // 2,
            total_plies=len(self.action_records),
            duration_seconds=max(0, int(time.perf_counter() - self._started_at)),
            final_board_state=serialize_quantum_board(self.engine.board),
            notes=self.config.notes,
        )
