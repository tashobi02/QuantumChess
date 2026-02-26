"""Core data models for quantum chess state and move outcomes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from backend.state import Color, PieceType, Position


@dataclass
class QuantumPiece:
    """A single logical chess piece with a probability distribution over squares."""

    piece_id: str
    piece_type: PieceType
    color: Color
    origin: Position
    branches: Dict[Position, float]
    has_moved: bool = False
    promoted_from: Optional[PieceType] = None

    def probability_at(self, square: Position) -> float:
        """Return marginal probability of the piece existing at `square`."""
        return self.branches.get(square, 0.0)

    def existence_probability(self) -> float:
        """Return total existence probability of the piece."""
        return float(sum(self.branches.values()))

    def is_eliminated(self) -> bool:
        """True when all branches have been removed."""
        return not self.branches

    def add_probability(self, square: Position, probability: float) -> None:
        """Increase branch probability at `square`."""
        self.branches[square] = self.branches.get(square, 0.0) + probability

    def set_probability(self, square: Position, probability: float) -> None:
        """Set branch probability at `square`."""
        self.branches[square] = probability

    def remove_square(self, square: Position) -> float:
        """Remove the branch at `square`, returning removed probability."""
        return self.branches.pop(square, 0.0)

    def collapse_to(self, square: Position) -> None:
        """Collapse the piece to one observed square at 100% probability."""
        self.branches = {square: 1.0}


@dataclass
class EntanglementRule:
    """A conditional dependency created by pass-through interactions."""

    trigger_piece_id: str
    trigger_square: Position
    trigger_present: bool
    affected_piece_id: str
    affected_square: Position
    reason: str = ""


@dataclass
class EnPassantState:
    """Tracks one-move en passant availability."""

    target_square: Optional[Position] = None
    capture_square: Optional[Position] = None
    pawn_piece_id: Optional[str] = None

    def clear(self) -> None:
        self.target_square = None
        self.capture_square = None
        self.pawn_piece_id = None


@dataclass
class MoveOutcome:
    """Result envelope returned by quantum engine operations."""

    success: bool
    message: str
    turn_consumed: bool = False
    events: List[str] = field(default_factory=list)
    capture_succeeded: Optional[bool] = None
    promoted_piece_id: Optional[str] = None
    winner: Optional[Color] = None

