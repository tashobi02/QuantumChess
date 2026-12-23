"""Quantum board state container."""

from __future__ import annotations

from contextlib import contextmanager
import copy
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

from backend.quantum.models import EnPassantState, EntanglementRule, QuantumPiece
from backend.state import Color, PieceType, Position


@dataclass
class QuantumBoard:
    """Board-level container for all pieces and quantum metadata."""

    pieces: Dict[str, QuantumPiece] = field(default_factory=dict)
    turn: Color = Color.WHITE
    move_number: int = 1
    move_log: List[str] = field(default_factory=list)
    entanglement_rules: List[EntanglementRule] = field(default_factory=list)
    en_passant: EnPassantState = field(default_factory=EnPassantState)
    winner: Optional[Color] = None
    _id_counter: int = 0
    _occupancy_index: Optional[Dict[Position, List[Tuple[QuantumPiece, float]]]] = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        if not self.pieces:
            self.setup_initial_position()

    def __getstate__(self) -> Dict[str, object]:
        # Strip transient lookup state so copy/deepcopy/pickle never carry an active index.
        state = self.__dict__.copy()
        state["_occupancy_index"] = None
        return state

    def copy(self) -> "QuantumBoard":
        """Return a deep copy of the board."""
        return copy.deepcopy(self)

    @contextmanager
    def occupancy_index(self) -> Iterator[None]:
        """Cache square occupancy while the board is read-only."""
        previous = self._occupancy_index
        if previous is None:
            index: Dict[Position, List[Tuple[QuantumPiece, float]]] = {}
            for piece in self.pieces.values():
                if piece.is_eliminated():
                    continue
                for square, probability in piece.branches.items():
                    if probability > 0.0:
                        index.setdefault(square, []).append((piece, probability))
            self._occupancy_index = index
        try:
            yield
        finally:
            self._occupancy_index = previous

    def _next_piece_id(self, piece_type: PieceType, color: Color, square: Position) -> str:
        self._id_counter += 1
        return f"{color.value}_{piece_type.value}_{square.to_algebraic()}_{self._id_counter}"

    def add_piece(
        self,
        piece_type: PieceType,
        color: Color,
        square: Position,
        probability: float = 1.0,
        *,
        piece_id: Optional[str] = None,
        has_moved: bool = False,
        branches: Optional[Dict[Position, float]] = None,
    ) -> QuantumPiece:
        """Create a piece and insert it into the board."""
        pid = piece_id or self._next_piece_id(piece_type, color, square)
        piece_branches = dict(branches) if branches is not None else {square: probability}
        piece = QuantumPiece(
            piece_id=pid,
            piece_type=piece_type,
            color=color,
            origin=square,
            branches=piece_branches,
            has_moved=has_moved,
        )
        self.pieces[pid] = piece
        return piece

    def remove_piece(self, piece_id: str) -> None:
        self.pieces.pop(piece_id, None)

    def get_piece(self, piece_id: str) -> Optional[QuantumPiece]:
        return self.pieces.get(piece_id)

    def active_pieces(self) -> List[QuantumPiece]:
        return [piece for piece in self.pieces.values() if not piece.is_eliminated()]

    def pieces_at(self, square: Position) -> List[Tuple[QuantumPiece, float]]:
        """Return all active pieces with non-zero probability on `square`."""
        if self._occupancy_index is not None:
            entries = self._occupancy_index.get(square)
            return list(entries) if entries else []
        result: List[Tuple[QuantumPiece, float]] = []
        for piece in self.active_pieces():
            probability = piece.probability_at(square)
            if probability > 0.0:
                result.append((piece, probability))
        return result

    def occupied(self, square: Position, *, exclude_piece_id: Optional[str] = None) -> bool:
        """True when any active piece (other than `exclude_piece_id`) has a branch at `square`."""
        for piece, probability in self.pieces_at(square):
            if exclude_piece_id and piece.piece_id == exclude_piece_id:
                continue
            if probability > 0.0:
                return True
        return False

    def occupied_by_other_piece(self, square: Position, piece_id: str) -> bool:
        """True when occupied by any piece that is not `piece_id`."""
        for piece, probability in self.pieces_at(square):
            if piece.piece_id == piece_id:
                continue
            if probability > 0.0:
                return True
        return False

    def setup_initial_position(self) -> None:
        """Initialize standard chess setup with all pieces in classical state."""
        self.pieces = {}
        self.turn = Color.WHITE
        self.move_number = 1
        self.move_log = []
        self.entanglement_rules = []
        self.en_passant = EnPassantState()
        self.winner = None
        self._id_counter = 0
        self._occupancy_index = None

        back_rank = [
            PieceType.ROOK,
            PieceType.KNIGHT,
            PieceType.BISHOP,
            PieceType.QUEEN,
            PieceType.KING,
            PieceType.BISHOP,
            PieceType.KNIGHT,
            PieceType.ROOK,
        ]

        for col, piece_type in enumerate(back_rank):
            self.add_piece(piece_type, Color.WHITE, Position(7, col))
            self.add_piece(piece_type, Color.BLACK, Position(0, col))

        for col in range(8):
            self.add_piece(PieceType.PAWN, Color.WHITE, Position(6, col))
            self.add_piece(PieceType.PAWN, Color.BLACK, Position(1, col))

