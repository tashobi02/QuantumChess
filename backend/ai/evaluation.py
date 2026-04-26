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


def _capture_target_square(engine: QuantumChessEngine, action: BotAction):
    """Return the defender square for one capture action (supports en passant)."""
    if (
        engine.board.en_passant.target_square == action.target
        and engine.board.en_passant.capture_square is not None
    ):
        return engine.board.en_passant.capture_square
    return action.target


def expected_capture_value(engine: QuantumChessEngine, action: BotAction, color: Color) -> float:
    """Expected piece value available on the action's target square."""
    if not action.is_capture:
        return 0.0

    opponent = opponent_color(color)
    values: Iterable[float]

    target_square = _capture_target_square(engine, action)
    values = (
        PIECE_VALUES[piece.piece_type] * probability
        for piece, probability in engine.board.pieces_at(target_square)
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
    actions = enumerate_legal_actions(engine, color=attacker_color)
    return king_threat_from_actions(
        engine,
        actions,
        defender_color=opponent_color(attacker_color),
    )


def king_threat_from_actions(
    engine: QuantumChessEngine,
    actions: list[BotAction],
    *,
    defender_color: Color,
) -> float:
    """Sum of P(king_at_target) over all capture actions — immediate king attack pressure.

    A value of 1.0 means the attacker has a 100% chance of being able to capture
    the defender's king this move.  Uses precomputed action list so no extra
    enumeration is needed when the caller already holds the list.
    """
    pressure = 0.0
    for action in actions:
        if not action.is_capture:
            continue
        target_square = _capture_target_square(engine, action)
        pressure += sum(
            probability
            for piece, probability in engine.board.pieces_at(target_square)
            if piece.color == defender_color and piece.piece_type == PieceType.KING
        )
    return pressure


def capture_pressure_from_actions(
    engine: QuantumChessEngine,
    actions: list[BotAction],
    *,
    defender_color: Color,
) -> float:
    """Expected material value the attacker can capture this move.

    Computes Σ P(piece_at_target) × piece_value over all legal captures, capped
    to one value per target square so multiple attackers converging on the same
    square do not inflate the score.
    """
    by_target: dict[str, float] = {}
    for action in actions:
        if not action.is_capture:
            continue
        target_square = _capture_target_square(engine, action)
        threatened_value = sum(
            PIECE_VALUES[piece.piece_type] * probability
            for piece, probability in engine.board.pieces_at(target_square)
            if piece.color == defender_color
        )
        if threatened_value <= 0.0:
            continue

        key = target_square.to_algebraic()
        current = by_target.get(key)
        if current is None or threatened_value > current:
            by_target[key] = threatened_value

    return sum(by_target.values())


def score_position(engine: QuantumChessEngine, color: Color) -> float:
    """Score a board from one side's perspective using the agreed v1 heuristic."""
    opponent = opponent_color(color)

    if engine.board.winner == color:
        return 100000.0
    if engine.board.winner == opponent:
        return -100000.0

    king_delta = king_existence_probability(engine.board, color) - king_existence_probability(engine.board, opponent)
    material_delta = expected_material(engine.board, color) - expected_material(engine.board, opponent)
    my_actions = enumerate_legal_actions(engine, color=color)
    opponent_actions = enumerate_legal_actions(engine, color=opponent)

    mobility_delta = len(my_actions) - len(opponent_actions)
    center_delta = center_control_score(engine.board, color) - center_control_score(engine.board, opponent)
    threat_delta = king_threat_from_actions(engine, my_actions, defender_color=opponent) - king_threat_from_actions(
        engine,
        opponent_actions,
        defender_color=color,
    )
    capture_pressure_delta = capture_pressure_from_actions(
        engine,
        my_actions,
        defender_color=opponent,
    ) - capture_pressure_from_actions(
        engine,
        opponent_actions,
        defender_color=color,
    )
    branch_delta = live_branch_count(engine.board, color) - live_branch_count(engine.board, opponent)

    return (
        (70.0 * king_delta)
        + (10.0 * material_delta)
        + (0.2 * mobility_delta)
        + (1.8 * center_delta)
        + (30.0 * threat_delta)
        + (2.2 * capture_pressure_delta)
        - (0.05 * branch_delta)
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
