"""Characterization tests that pin controller behavior across dead-code cleanup."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import build_controller, enumerate_legal_actions
from backend.ai.controllers import (
    CONTROLLER_CATALOG,
    HeuristicV2BotController,
    MCTSBotController,
)
from backend.ai.models import ActionKind, AgentIdentity, BotAction
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType, Position


def _small_engine() -> QuantumChessEngine:
    board = QuantumBoard()
    board.pieces = {}
    board.turn = Color.WHITE
    board.move_number = 1
    board.move_log = []
    board.entanglement_rules = []
    board.en_passant.clear()
    board.winner = None
    for piece_type, color, square, piece_id in (
        (PieceType.KING, Color.WHITE, "e1", "wk"),
        (PieceType.PAWN, Color.WHITE, "e2", "wp"),
        (PieceType.KING, Color.BLACK, "e8", "bk"),
        (PieceType.PAWN, Color.BLACK, "d3", "bp"),
    ):
        board.add_piece(
            piece_type,
            color,
            Position.from_algebraic(square),
            piece_id=piece_id,
            has_moved=False,
            branches={Position.from_algebraic(square): 1.0},
        )
    return QuantumChessEngine(board)


def _identity() -> AgentIdentity:
    return AgentIdentity(name="test", kind="bot")


def _regular(piece_id: str, source: str, target: str, *, capture: bool = False) -> BotAction:
    return BotAction(
        action_kind=ActionKind.REGULAR,
        piece_id=piece_id,
        source=Position.from_algebraic(source),
        target=Position.from_algebraic(target),
        is_capture=capture,
    )


def test_heuristic_v2_same_seed_is_deterministic() -> None:
    engine = _small_engine()
    actions = enumerate_legal_actions(engine)
    first = build_controller("heuristic_v2", Color.WHITE, seed=11, move_time_limit_ms=None)
    second = build_controller("heuristic_v2", Color.WHITE, seed=11, move_time_limit_ms=None)

    decision_a = first.choose_action(engine, list(actions))
    decision_b = second.choose_action(engine, list(actions))

    assert decision_a.action == decision_b.action
    assert decision_a.chosen_score == decision_b.chosen_score
    assert decision_a.diagnostics.get("search_mode") == "maximin_2ply"


@pytest.mark.parametrize(
    ("controller_cls", "reversal_penalty"),
    [(HeuristicV2BotController, -1.8), (MCTSBotController, -0.9)],
)
def test_anti_repetition_adjustment_values(controller_cls, reversal_penalty) -> None:
    controller = controller_cls(color=Color.WHITE, agent_identity=_identity(), seed=1)
    previous = _regular("wp", "e2", "e3")
    reversal = _regular("wp", "e3", "e2")

    assert controller._anti_repetition_adjustment(reversal) == 0.0  # no previous move

    controller._last_action = previous
    assert controller._anti_repetition_adjustment(reversal) == reversal_penalty
    assert controller._anti_repetition_adjustment(_regular("wp", "e3", "e4")) == 0.0
    assert controller._anti_repetition_adjustment(_regular("wk", "e3", "e2")) == 0.0
    assert controller._anti_repetition_adjustment(_regular("wp", "e3", "e2", capture=True)) == 0.0

    controller._last_action = _regular("wp", "e2", "e3", capture=True)
    assert controller._anti_repetition_adjustment(reversal) == 0.0


def test_heuristic_v2_accepts_all_tuning_kwargs() -> None:
    controller = HeuristicV2BotController(
        color=Color.WHITE,
        agent_identity=_identity(),
        seed=3,
        max_move_time_ms=None,
        max_root_candidates=5,
        max_reply_candidates=6,
        search_depth=2,
        max_deepening_candidates=2,
        max_counter_candidates=3,
    )
    assert controller.max_root_candidates == 5
    assert controller.max_reply_candidates == 6
    assert controller.search_depth == 2
    assert controller.max_deepening_candidates == 2
    assert controller.max_counter_candidates == 3


@pytest.mark.parametrize("key", sorted(CONTROLLER_CATALOG))
def test_build_controller_builds_every_catalog_key(key: str) -> None:
    controller = build_controller(key, Color.WHITE, seed=1, move_time_limit_ms=50)
    assert controller is not None
    assert hasattr(controller, "choose_action")
