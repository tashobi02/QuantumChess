"""Characterize retained classical state and its engine/GUI consumers."""

import os
from pathlib import Path
import subprocess
import sys

from backend.engine import ChessEngine
from backend.state import ChessBoard, Color, Piece, PieceType, Position


def test_initial_board_and_king_lookup():
    board = ChessBoard()
    assert len(board.pieces) == 32
    assert board.turn == Color.WHITE
    king = board.get_piece_at(Position.from_algebraic("e1"))
    assert king is not None
    assert king.piece_type == PieceType.KING
    assert king.color == Color.WHITE


def test_piece_probability_lookup():
    e2 = Position.from_algebraic("e2")
    e4 = Position.from_algebraic("e4")
    piece = Piece(PieceType.PAWN, Color.WHITE, {e2: 0.75, e4: 0.25})
    assert piece.is_at(e2) == 0.75
    assert piece.is_at(e4) == 0.25
    assert piece.is_at(Position.from_algebraic("e3")) == 0.0


def test_board_copy_is_independent():
    original = ChessBoard()
    copied = original.copy()
    e2 = Position.from_algebraic("e2")
    e4 = Position.from_algebraic("e4")
    pawn = copied.get_piece_at(e2)
    assert pawn is not None
    assert pawn is not original.get_piece_at(e2)
    pawn.positions = {e4: 1.0}
    pawn.has_moved = True
    copied.turn = Color.BLACK
    copied.move_history.append((e2, e4))
    copied.move_history_notation.append("e4")
    copied.captured_pieces[Color.BLACK].append(copied.pieces.pop())

    original_pawn = original.get_piece_at(e2)
    assert original_pawn is not None
    assert original_pawn.positions == {e2: 1.0}
    assert not original_pawn.has_moved
    assert original.get_piece_at(e4) is None
    assert original.turn == Color.WHITE
    assert original.move_history == []
    assert original.move_history_notation == []
    assert original.captured_pieces == {Color.WHITE: [], Color.BLACK: []}
    assert len(original.pieces) == 32
    assert len(copied.pieces) == 31


def test_board_repr_has_file_labels():
    assert repr(ChessBoard()).splitlines()[-1] == "  a b c d e f g h"


def test_classical_opening_move():
    engine = ChessEngine()
    e2 = Position.from_algebraic("e2")
    e4 = Position.from_algebraic("e4")
    pawn = engine.board.get_piece_at(e2)
    assert engine.make_move(e2, e4)
    assert engine.board.turn == Color.BLACK
    assert engine.board.get_piece_at(e2) is None
    assert engine.board.get_piece_at(e4) is pawn
    assert engine.board.move_history[-1] == (e2, e4)


def test_gui_module_imports_with_dummy_sdl():
    # A fresh interpreter proves import succeeds even if other tests imported it.
    environment = os.environ.copy()
    environment.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    result = subprocess.run(
        [sys.executable, "-c", "import frontend.pygame_app"],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
