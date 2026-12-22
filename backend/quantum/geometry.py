"""Board geometry helpers for legal move-shape validation."""

from __future__ import annotations

from typing import List, Optional, Tuple

from backend.quantum.models import QuantumPiece
from backend.state import PieceType, Position


def is_sliding_piece(piece_type: PieceType) -> bool:
    """Return True for piece types that traverse intermediate path squares."""
    return piece_type in {PieceType.BISHOP, PieceType.ROOK, PieceType.QUEEN}


def _delta(source: Position, target: Position) -> Tuple[int, int]:
    return target.row - source.row, target.col - source.col


def _normalize_step(delta_row: int, delta_col: int) -> Tuple[int, int]:
    row_step = 0 if delta_row == 0 else (1 if delta_row > 0 else -1)
    col_step = 0 if delta_col == 0 else (1 if delta_col > 0 else -1)
    return row_step, col_step


def is_castling_geometry(piece: QuantumPiece, source: Position, target: Position) -> bool:
    """Shape-only check for king-side or queen-side castling displacement."""
    if piece.piece_type != PieceType.KING:
        return False
    home_row = 7 if piece.color.value == "white" else 0
    if source.row != home_row or source.col != 4:
        return False
    return source.row == target.row and abs(target.col - source.col) == 2


def squares_between(source: Position, target: Position) -> List[Position]:
    """Return strictly intermediate squares on a straight/diagonal line, else empty list."""
    delta_row, delta_col = _delta(source, target)
    if delta_row == 0 and delta_col == 0:
        return []

    same_row = delta_row == 0
    same_col = delta_col == 0
    diagonal = abs(delta_row) == abs(delta_col)
    if not (same_row or same_col or diagonal):
        return []

    step_row, step_col = _normalize_step(delta_row, delta_col)
    distance = max(abs(delta_row), abs(delta_col))
    squares: List[Position] = []
    for step in range(1, distance):
        squares.append(Position(source.row + step_row * step, source.col + step_col * step))
    return squares


def is_valid_geometry(
    piece: QuantumPiece,
    source: Position,
    target: Position,
    *,
    capture: bool,
    allow_castling: bool = True,
) -> bool:
    """Validate piece movement geometry independent of occupancy/probability."""
    if source == target:
        return False

    delta_row, delta_col = _delta(source, target)
    abs_row, abs_col = abs(delta_row), abs(delta_col)

    if piece.piece_type == PieceType.KNIGHT:
        return (abs_row, abs_col) in {(1, 2), (2, 1)}

    if piece.piece_type == PieceType.BISHOP:
        return abs_row == abs_col

    if piece.piece_type == PieceType.ROOK:
        return delta_row == 0 or delta_col == 0

    if piece.piece_type == PieceType.QUEEN:
        return delta_row == 0 or delta_col == 0 or abs_row == abs_col

    if piece.piece_type == PieceType.KING:
        if abs_row <= 1 and abs_col <= 1:
            return True
        if capture:
            # Castling displacement is never a capture move.
            return False
        return allow_castling and is_castling_geometry(piece, source, target)

    if piece.piece_type == PieceType.PAWN:
        direction = -1 if piece.color.value == "white" else 1
        start_row = 6 if piece.color.value == "white" else 1
        if capture:
            return delta_row == direction and abs_col == 1
        if delta_col != 0:
            return False
        if delta_row == direction:
            return True
        if delta_row == 2 * direction and source.row == start_row and not piece.has_moved:
            return True
        return False

    return False


def rook_castling_squares(king_source: Position, king_target: Position) -> Optional[Tuple[Position, Position]]:
    """Return rook source/target squares for castling displacements."""
    if king_target.col == king_source.col + 2:
        return Position(king_source.row, 7), Position(king_source.row, 5)
    if king_target.col == king_source.col - 2:
        return Position(king_source.row, 0), Position(king_source.row, 3)
    return None

