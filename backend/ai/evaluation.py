"""Board evaluation helpers used by the quantum bots and analytics layer."""

from __future__ import annotations

import json
from typing import Iterable

from backend.ai.actions import enumerate_legal_actions
from backend.ai.models import BotAction
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType


PIECE_VALUES: dict[PieceType, float] = {
    PieceType.PAWN: 1.0,
    PieceType.KNIGHT: 3.0,
    PieceType.BISHOP: 3.0,
    PieceType.ROOK: 5.0,
    PieceType.QUEEN: 9.0,
    PieceType.KING: 100.0,
}

# Central squares are weighted to reward stable control of key board zones.
_CORE_CENTER = {
    "d4", "e4", "d5", "e5",
}
_INNER_RING_CENTER = {
    "c3", "d3", "e3", "f3",
    "c4", "f4",
    "c5", "f5",
    "c6", "d6", "e6", "f6",
}


def opponent_color(color: Color) -> Color:
    """Return the opposing side."""
    return Color.BLACK if color == Color.WHITE else Color.WHITE


def expected_material(board: QuantumBoard, color: Color) -> float:
    """Return expected material based on piece existence probabilities."""
    total = 0.0
    for piece in board.pieces.values():
        if piece.color != color:
            continue
        total += PIECE_VALUES[piece.piece_type] * piece.existence_probability()
    return total


def live_branch_count(board: QuantumBoard, color: Color) -> int:
    """Count the active probability branches for one side."""
    return sum(
        len(piece.branches)
        for piece in board.pieces.values()
        if piece.color == color and not piece.is_eliminated()
    )


def king_existence_probability(board: QuantumBoard, color: Color) -> float:
    """Return the total king existence probability for one color."""
    return sum(
        piece.existence_probability()
        for piece in board.pieces.values()
        if piece.color == color and piece.piece_type == PieceType.KING
    )


def mobility(engine: QuantumChessEngine, color: Color) -> int:
    """Count legal actions available to a side on the given board."""
    return len(enumerate_legal_actions(engine, color=color))


def expected_capture_value(engine: QuantumChessEngine, action: BotAction, color: Color) -> float:
    """Expected piece value available on the action's target square."""
    if not action.is_capture:
        return 0.0

    opponent = opponent_color(color)
    values: Iterable[float]

    if engine.board.en_passant.target_square == action.target and engine.board.en_passant.capture_square is not None:
        values = (
            PIECE_VALUES[piece.piece_type] * probability
            for piece, probability in engine.board.pieces_at(engine.board.en_passant.capture_square)
            if piece.color == opponent
        )
    else:
        values = (
            PIECE_VALUES[piece.piece_type] * probability
            for piece, probability in engine.board.pieces_at(action.target)
            if piece.color == opponent
        )
    return sum(values)


def center_control_score(board: QuantumBoard, color: Color) -> float:
    """Return weighted center control based on branch probabilities."""
    score = 0.0
    for piece in board.pieces.values():
        if piece.color != color or piece.is_eliminated():
            continue
        for square, probability in piece.branches.items():
            algebraic = square.to_algebraic()
            if algebraic in _CORE_CENTER:
                score += 1.0 * probability
            elif algebraic in _INNER_RING_CENTER:
                score += 0.5 * probability
    return score


def king_threat_pressure(engine: QuantumChessEngine, attacker_color: Color) -> float:
    """Estimate pressure on opponent king squares from immediately legal captures."""
    opponent = opponent_color(attacker_color)
    pressure = 0.0
    for action in enumerate_legal_actions(engine, color=attacker_color):
        if not action.is_capture:
            continue
        target_square = action.target
        if (
            engine.board.en_passant.target_square == action.target
            and engine.board.en_passant.capture_square is not None
        ):
            target_square = engine.board.en_passant.capture_square
        pressure += sum(
            probability
            for piece, probability in engine.board.pieces_at(target_square)
            if piece.color == opponent and piece.piece_type == PieceType.KING
        )
    return pressure


def score_position(engine: QuantumChessEngine, color: Color) -> float:
    """Score a board from one side's perspective using the agreed v1 heuristic."""
    opponent = opponent_color(color)

    if engine.board.winner == color:
        return 100000.0
    if engine.board.winner == opponent:
        return -100000.0

    king_delta = king_existence_probability(engine.board, color) - king_existence_probability(engine.board, opponent)
    material_delta = expected_material(engine.board, color) - expected_material(engine.board, opponent)
    mobility_delta = mobility(engine, color) - mobility(engine, opponent)
    center_delta = center_control_score(engine.board, color) - center_control_score(engine.board, opponent)
    threat_delta = king_threat_pressure(engine, color) - king_threat_pressure(engine, opponent)
    branch_delta = live_branch_count(engine.board, color) - live_branch_count(engine.board, opponent)

    return (
        (60.0 * king_delta)
        + (10.0 * material_delta)
        + (0.25 * mobility_delta)
        + (2.0 * center_delta)
        + (18.0 * threat_delta)
        - (0.1 * branch_delta)
    )


def repetition_key(board: QuantumBoard) -> str:
    """Return the canonical repetition hash payload for the current position."""
    payload = {
        "turn": board.turn.value,
        "pieces": [
            {
                "piece_id": piece.piece_id,
                "piece_type": piece.piece_type.value,
                "color": piece.color.value,
                "origin": piece.origin.to_algebraic(),
                "has_moved": piece.has_moved,
                "promoted_from": piece.promoted_from.value if piece.promoted_from else None,
                "branches": sorted(
                    [
                        (square.to_algebraic(), round(probability, 10))
                        for square, probability in piece.branches.items()
                    ]
                ),
            }
            for piece in sorted(board.pieces.values(), key=lambda item: item.piece_id)
        ],
        "entanglement_rules": sorted(
            [
                (
                    rule.trigger_piece_id,
                    rule.trigger_square.to_algebraic(),
                    rule.trigger_present,
                    rule.affected_piece_id,
                    rule.affected_square.to_algebraic(),
                    rule.reason,
                )
                for rule in board.entanglement_rules
            ]
        ),
        "en_passant": {
            "target_square": board.en_passant.target_square.to_algebraic()
            if board.en_passant.target_square
            else None,
            "capture_square": board.en_passant.capture_square.to_algebraic()
            if board.en_passant.capture_square
            else None,
            "pawn_piece_id": board.en_passant.pawn_piece_id,
        },
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))
