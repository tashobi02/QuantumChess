"""Shared models and protocols for quantum AI simulation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Protocol

from backend.state import Color, Position


class ActionKind(Enum):
    """Kinds of engine actions a bot or human controller can execute."""

    REGULAR = "regular"
    SPLIT = "split"
    MERGE = "merge"


@dataclass(frozen=True)
class BotAction:
    """A controller action expressed in engine-ready coordinates."""

    action_kind: ActionKind
    piece_id: str
    source: Position
    target: Position
    secondary: Optional[Position] = None
    is_capture: bool = False

    def source_squares(self) -> list[Position]:
        """Return all source squares consumed by this action."""
        if self.action_kind == ActionKind.MERGE and self.secondary is not None:
            return [self.source, self.secondary]
        return [self.source]

    def target_squares(self) -> list[Position]:
        """Return all target squares created or tested by this action."""
        if self.secondary is None:
            return [self.target]
        if self.action_kind == ActionKind.SPLIT:
            return [self.target, self.secondary]
        return [self.target]

    def short_label(self) -> str:
        """Human-readable move description for logs and debugging."""
        if self.action_kind == ActionKind.SPLIT and self.secondary is not None:
            return (
                f"{self.action_kind.value}:{self.source.to_algebraic()}->"
                f"{self.target.to_algebraic()}|{self.secondary.to_algebraic()}"
            )
        if self.action_kind == ActionKind.MERGE and self.secondary is not None:
            return (
                f"{self.action_kind.value}:{self.source.to_algebraic()}+"
                f"{self.secondary.to_algebraic()}->{self.target.to_algebraic()}"
            )
        suffix = "x" if self.is_capture else "->"
        return (
            f"{self.action_kind.value}:{self.source.to_algebraic()}"
            f"{suffix}{self.target.to_algebraic()}"
        )


@dataclass
class BotDecision:
    """A controller decision plus the metadata gathered while choosing it."""

    action: BotAction
    chosen_score: Optional[float]
    candidate_count: int
    decision_time_ms: float
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentIdentity:
    """Stable identity for humans and bots used in persistence and summaries."""

    name: str
    kind: str
    strategy_name: str = ""
    version: str = ""
    config_json: dict[str, Any] = field(default_factory=dict)


class Controller(Protocol):
    """Controller protocol shared by humans and bots."""

    color: Color
    agent_identity: AgentIdentity

    def choose_action(
        self,
        engine: Any,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        """Pick one action from the supplied legal action list."""


@dataclass
class MatchConfig:
    """Configuration shared by CLI simulations and GUI matches."""

    white_controller_key: str = "human"
    black_controller_key: str = "human"
    white_name: str = "Player 1"
    black_name: str = "Player 2"
    seed: Optional[int] = None
    max_full_moves: int = 200
    bot_delay_ms: int = 250
    move_time_limit_ms: Optional[int] = None
    notes: Optional[str] = None

    @property
    def mode(self) -> str:
        """Return the match mode derived from controller assignments."""
        white_human = self.white_controller_key == "human"
        black_human = self.black_controller_key == "human"
        if white_human and black_human:
            return "human_vs_human"
        if white_human or black_human:
            return "human_vs_bot"
        return "bot_vs_bot"


@dataclass
class MatchActionRecord:
    """Committed action plus the persisted analytics payload for that ply."""

    ply_number: int
    color: Color
    action: BotAction
    notation: str
    message: str
    capture_succeeded: Optional[bool]
    promoted_piece_id: Optional[str]
    decision_time_ms: float
    chosen_score: Optional[float]
    events: list[str] = field(default_factory=list)
    board_state: dict[str, Any] = field(default_factory=dict)


@dataclass
class SideMetricsSummary:
    """Aggregated per-side metrics for one completed match."""

    agent: AgentIdentity
    color: Color
    turns: int = 0
    actions_total: int = 0
    regular_actions: int = 0
    split_actions: int = 0
    merge_actions: int = 0
    capture_attempts: int = 0
    capture_successes: int = 0
    promotions: int = 0
    legal_action_total: int = 0
    live_branch_total: float = 0.0
    expected_material_total: float = 0.0
    king_existence_total: float = 0.0
    decision_time_total_ms: float = 0.0
    initial_expected_material: Optional[float] = None
    final_expected_material: float = 0.0
    initial_king_existence: Optional[float] = None
    final_king_existence: float = 0.0
    won: bool = False
    lost: bool = False
    drawn: bool = False

    @property
    def average_legal_actions(self) -> float:
        return self.legal_action_total / self.turns if self.turns else 0.0

    @property
    def average_live_branches(self) -> float:
        return self.live_branch_total / self.turns if self.turns else 0.0

    @property
    def average_expected_material(self) -> float:
        return self.expected_material_total / self.turns if self.turns else 0.0

    @property
    def average_king_existence(self) -> float:
        return self.king_existence_total / self.turns if self.turns else 0.0

    @property
    def average_decision_time_ms(self) -> float:
        return self.decision_time_total_ms / self.turns if self.turns else 0.0

    @property
    def expected_material_swing(self) -> float:
        if self.initial_expected_material is None:
            return 0.0
        return self.final_expected_material - self.initial_expected_material

    @property
    def king_probability_swing(self) -> float:
        if self.initial_king_existence is None:
            return 0.0
        return self.final_king_existence - self.initial_king_existence


@dataclass
class MatchResult:
    """Final match payload used for CLI reports, GUI summaries, and DB writes."""

    seed: int
    mode: str
    white_agent: AgentIdentity
    black_agent: AgentIdentity
    white_summary: SideMetricsSummary
    black_summary: SideMetricsSummary
    action_records: list[MatchActionRecord]
    winner: Optional[Color]
    result_type: str
    full_moves: int
    total_plies: int
    duration_seconds: int
    final_board_state: dict[str, Any]
    notes: Optional[str] = None
    match_id: Optional[int] = None

    def summary_for(self, color: Color) -> SideMetricsSummary:
        """Return the matching side summary."""
        return self.white_summary if color == Color.WHITE else self.black_summary
