"""Shared controller catalog and bot implementations."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Optional

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.evaluation import (
    expected_capture_value,
    live_branch_count,
    opponent_color,
    score_position,
)
from backend.ai.models import AgentIdentity, BotAction, BotDecision, Color, Controller
from backend.quantum import QuantumChessEngine, RandomBernoulliSampler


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

    def choose_action(self, engine: QuantumChessEngine, legal_actions: list[BotAction]) -> BotDecision:
        raise RuntimeError("Human controllers do not choose actions automatically.")


@dataclass
class RandomBotController:
    """Baseline bot that samples uniformly from legal actions."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(self, engine: QuantumChessEngine, legal_actions: list[BotAction]) -> BotDecision:
        start = time.perf_counter()
        action = self._rng.choice(list(legal_actions))
        return BotDecision(
            action=action,
            chosen_score=None,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
        )


@dataclass
class HeuristicBotController:
    """One-ply bot that scores each legal action using the agreed heuristic."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(self, engine: QuantumChessEngine, legal_actions: list[BotAction]) -> BotDecision:
        start = time.perf_counter()
        scored_actions: list[tuple[float, BotAction]] = []

        for action in legal_actions:
            eval_seed = self._rng.randrange(2**32)
            probe_engine = QuantumChessEngine(
                board=engine.board.copy(),
                sampler=RandomBernoulliSampler(seed=eval_seed),
            )
            outcome = apply_action(probe_engine, action)
            if not outcome.success:
                continue

            score = score_position(probe_engine, self.color)
            score += 8.0 * expected_capture_value(engine, action, self.color)
            if outcome.promoted_piece_id:
                score += 9.0
            score -= 0.5 * live_branch_count(probe_engine.board, self.color)
            score += self._rng.uniform(-0.25, 0.25)
            scored_actions.append((score, action))

        if not scored_actions:
            raise RuntimeError("Heuristic bot could not score any legal actions.")

        scored_actions.sort(key=lambda item: (item[0], item[1].short_label()))
        chosen_score, chosen_action = scored_actions[-1]
        return BotDecision(
            action=chosen_action,
            chosen_score=chosen_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "top_score": chosen_score,
                "opponent": opponent_color(self.color).value,
            },
        )


CONTROLLER_CATALOG: dict[str, ControllerDefinition] = {
    "human": ControllerDefinition(key="human", label="Human", kind="human"),
    "random_v1": ControllerDefinition(
        key="random_v1",
        label="Random Bot",
        kind="bot",
        strategy_name="random_v1",
        version="v1",
    ),
    "heuristic_v1": ControllerDefinition(
        key="heuristic_v1",
        label="Heuristic Bot",
        kind="bot",
        strategy_name="heuristic_v1",
        version="v1",
    ),
}

CONTROLLER_ORDER = ["human", "random_v1", "heuristic_v1"]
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
    human_name: Optional[str] = None,
) -> Controller:
    """Instantiate a controller from the shared catalog."""
    definition = CONTROLLER_CATALOG[key]
    if definition.kind == "human":
        return HumanController(
            color=color,
            agent_identity=AgentIdentity(
                name=human_name or ("Player 1" if color == Color.WHITE else "Player 2"),
                kind="human",
            ),
        )

    agent_identity = AgentIdentity(
        name=definition.label,
        kind="bot",
        strategy_name=definition.strategy_name,
        version=definition.version,
        config_json={"seeded": seed is not None},
    )
    if key == "random_v1":
        return RandomBotController(color=color, agent_identity=agent_identity, seed=seed)
    if key == "heuristic_v1":
        return HeuristicBotController(color=color, agent_identity=agent_identity, seed=seed)
    raise KeyError(f"Unknown controller key: {key}")


def controller_label(key: str) -> str:
    """Return the user-facing label for one controller key."""
    return CONTROLLER_CATALOG[key].label


def automated_controller_keys() -> list[str]:
    """Return controller keys that can drive fully automated matches."""
    return list(BOT_CATALOG.keys())
