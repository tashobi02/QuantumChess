"""Characterize retained SplitMind limits and selection behavior."""

import pytest

from backend.ai import simple_minimax as minimax
from backend.ai.models import ActionKind, BotAction
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType, Position


def test_candidate_caps_fit_action_budget() -> None:
    assert minimax.MAX_ACTIONS == 20
    assert (minimax.MAX_REGULAR, minimax.MAX_SPLIT, minimax.MAX_MERGE) == (12, 4, 4)
    assert minimax.MAX_REGULAR + minimax.MAX_SPLIT + minimax.MAX_MERGE <= minimax.MAX_ACTIONS


def test_count_quantum_pieces_is_color_specific_and_excludes_classical_and_eliminated() -> None:
    board = QuantumBoard()
    board.pieces.clear()
    for color, squares in [
        (Color.WHITE, ["a1", "a2"]),
        (Color.WHITE, ["b1", "b2", "b3"]),
        (Color.BLACK, ["c7", "c8"]),
        (Color.WHITE, ["d1"]),
        (Color.BLACK, ["d8"]),
        (Color.WHITE, []),
        (Color.BLACK, []),
    ]:
        board.add_piece(
            PieceType.ROOK,
            color,
            Position.from_algebraic(squares[0] if squares else "h1"),
            branches={Position.from_algebraic(square): 1 / len(squares) for square in squares},
        )
    engine = QuantumChessEngine(board)

    assert minimax.count_quantum_pieces(engine, Color.WHITE) == 2
    assert minimax.count_quantum_pieces(engine, Color.BLACK) == 1
    board.pieces.clear()
    assert minimax.count_quantum_pieces(engine, Color.WHITE) == 0


@pytest.mark.parametrize("preserve_order", [False, True])
@pytest.mark.parametrize("regular_count,capture_count", [(0, 0), (8, 3), (20, 4), (30, 5), (30, 25)])
def test_regular_action_filter_caps_and_prioritizes_captures(
    preserve_order: bool, regular_count: int, capture_count: int,
) -> None:
    # Quiet moves precede captures so truncation must actively prioritize captures.
    regular = [
        BotAction(
            ActionKind.REGULAR, f"piece_{index}", Position(0, index // 8),
            Position(1, index % 8), is_capture=index >= regular_count - capture_count,
        )
        for index in range(regular_count)
    ]
    quantum = [
        BotAction(kind, "quantum", Position(2, 0), Position(3, 0), Position(4, 0))
        for kind in (ActionKind.SPLIT, ActionKind.MERGE)
    ]
    actions = quantum[:1] + regular + quantum[1:]
    original = list(actions)

    selected = minimax._filter_actions_for_minimax(actions, preserve_order=preserve_order)

    assert actions == original
    assert len(selected) == min(regular_count, minimax.MAX_ACTIONS)
    assert all(action.action_kind == ActionKind.REGULAR for action in selected)
    assert all(action in regular for action in selected)
    if regular_count <= minimax.MAX_ACTIONS:
        assert selected == regular
    else:
        retained_captures = min(capture_count, minimax.MAX_ACTIONS)
        assert all(action.is_capture for action in selected[:retained_captures])
        assert all(not action.is_capture for action in selected[retained_captures:])
        if preserve_order:
            assert selected[:retained_captures] == regular[-capture_count:][:retained_captures]


def test_branch_limits_keep_most_probable_branches_and_normalize() -> None:
    board = QuantumBoard()
    board.pieces.clear()
    branches = {
        Position.from_algebraic(square): probability
        for square, probability in zip(["a1", "a2", "a3", "a4", "a5"], [0.125, 0.15, 0.2, 0.25, 0.275])
    }
    piece = board.add_piece(PieceType.ROOK, Color.WHITE, Position(0, 0), branches=branches)
    classical = board.add_piece(PieceType.ROOK, Color.BLACK, Position.from_algebraic("h8"))
    eliminated = board.add_piece(PieceType.ROOK, Color.BLACK, Position.from_algebraic("g8"), branches={})
    engine = QuantumChessEngine(board)

    minimax.enforce_branch_limits(engine)

    assert len(piece.branches) == minimax.MAX_BRANCH_PER_PIECE
    assert set(piece.branches) == {Position.from_algebraic(square) for square in ["a3", "a4", "a5"]}
    for square, probability in piece.branches.items():
        assert probability == pytest.approx(branches[square] / 0.725)
    for active in board.active_pieces():
        assert len(active.branches) <= minimax.MAX_BRANCH_PER_PIECE
        assert sum(active.branches.values()) == pytest.approx(1.0)
    assert classical.branches == {Position.from_algebraic("h8"): 1.0}
    assert eliminated.is_eliminated()
