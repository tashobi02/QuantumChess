"""Chess game state management with quantum-inspired mechanics."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Tuple, Optional
import copy


class PieceType(Enum):
	"""Types of chess pieces."""
	KING = "king"
	QUEEN = "queen"
	ROOK = "rook"
	BISHOP = "bishop"
	KNIGHT = "knight"
	PAWN = "pawn"


class Color(Enum):
	"""Piece colors."""
	WHITE = "white"
	BLACK = "black"


@dataclass(frozen=True)
class Position:
	"""Chess board position (0-7 for both row and col)."""
	row: int
	col: int
	
	def __post_init__(self):
		if not (0 <= self.row <= 7 and 0 <= self.col <= 7):
			raise ValueError(f"Invalid position: ({self.row}, {self.col})")
	
	def to_algebraic(self) -> str:
		"""Convert to algebraic notation (e.g., 'e4')."""
		return f"{chr(ord('a') + self.col)}{8 - self.row}"
	
	@classmethod
	def from_algebraic(cls, notation: str) -> "Position":
		"""Create position from algebraic notation (e.g., 'e4')."""
		col = ord(notation[0].lower()) - ord('a')
		row = 8 - int(notation[1])
		return cls(row, col)


@dataclass
class Piece:
	"""Chess piece with optional quantum superposition."""
	piece_type: PieceType
	color: Color
	# For quantum mechanics: position -> probability
	# For now, we'll use a single position with 100% probability
	positions: Dict[Position, float] = field(default_factory=dict)
	has_moved: bool = False  # For castling and pawn double-move
	
	def __post_init__(self):
		"""Ensure probabilities sum to 1.0."""
		if self.positions:
			total = sum(self.positions.values())
			if abs(total - 1.0) > 0.0001:
				raise ValueError(f"Probabilities must sum to 1.0, got {total}")
	
	@property
	def primary_position(self) -> Optional[Position]:
		"""Get the most probable position (or only position for classical pieces)."""
		if not self.positions:
			return None
		return max(self.positions.items(), key=lambda x: x[1])[0]
	
	def is_at(self, position: Position) -> float:
		"""Return probability of piece being at given position."""
		return self.positions.get(position, 0.0)


class ChessBoard:
	"""Chess board state with pieces."""
	
	def __init__(self):
		self.pieces: List[Piece] = []
		self.turn: Color = Color.WHITE
		self.move_history: List[Tuple[Position, Position]] = []
		self.move_history_notation: List[str] = []  # Algebraic notation of moves
		# En passant metadata for the current side to move.
		# target: square the capturing pawn would move to
		# capture_pos: square of the pawn that can be captured en passant
		self.en_passant_target: Optional[Position] = None
		self.en_passant_capture_pos: Optional[Position] = None
		self.captured_pieces: Dict[Color, List[Piece]] = {Color.WHITE: [], Color.BLACK: []}
		self.is_check: bool = False
		self.is_checkmate: bool = False
		self._setup_initial_position()
	
	def _setup_initial_position(self):
		"""Set up standard chess starting position."""
		# White pieces (row 7 and 6)
		# Back rank
		white_back_rank = [
			(PieceType.ROOK, Position(7, 0)),
			(PieceType.KNIGHT, Position(7, 1)),
			(PieceType.BISHOP, Position(7, 2)),
			(PieceType.QUEEN, Position(7, 3)),
			(PieceType.KING, Position(7, 4)),
			(PieceType.BISHOP, Position(7, 5)),
			(PieceType.KNIGHT, Position(7, 6)),
			(PieceType.ROOK, Position(7, 7)),
		]
		
		for piece_type, pos in white_back_rank:
			self.pieces.append(Piece(piece_type, Color.WHITE, {pos: 1.0}))
		
		# White pawns
		for col in range(8):
			pos = Position(6, col)
			self.pieces.append(Piece(PieceType.PAWN, Color.WHITE, {pos: 1.0}))
		
		# Black pieces (row 0 and 1)
		# Back rank
		black_back_rank = [
			(PieceType.ROOK, Position(0, 0)),
			(PieceType.KNIGHT, Position(0, 1)),
			(PieceType.BISHOP, Position(0, 2)),
			(PieceType.QUEEN, Position(0, 3)),
			(PieceType.KING, Position(0, 4)),
			(PieceType.BISHOP, Position(0, 5)),
			(PieceType.KNIGHT, Position(0, 6)),
			(PieceType.ROOK, Position(0, 7)),
		]
		
		for piece_type, pos in black_back_rank:
			self.pieces.append(Piece(piece_type, Color.BLACK, {pos: 1.0}))
		
		# Black pawns
		for col in range(8):
			pos = Position(1, col)
			self.pieces.append(Piece(PieceType.PAWN, Color.BLACK, {pos: 1.0}))
	
	def get_piece_at(self, position: Position) -> Optional[Piece]:
		"""Get piece at given position (if probability > 0.5)."""
		for piece in self.pieces:
			if piece.is_at(position) > 0.5:
				return piece
		return None
	
	def get_all_pieces_at(self, position: Position) -> List[Tuple[Piece, float]]:
		"""Get all pieces that might be at position with their probabilities."""
		result = []
		for piece in self.pieces:
			prob = piece.is_at(position)
			if prob > 0.0:
				result.append((piece, prob))
		return result
	
	def copy(self) -> "ChessBoard":
		"""Create a deep copy of the board state."""
		return copy.deepcopy(self)
	
	def __repr__(self) -> str:
		"""String representation of the board."""
		lines = []
		for row in range(8):
			line = []
			for col in range(8):
				pos = Position(row, col)
				piece = self.get_piece_at(pos)
				if piece:
					symbol = {
						(PieceType.KING, Color.WHITE): '♔',
						(PieceType.QUEEN, Color.WHITE): '♕',
						(PieceType.ROOK, Color.WHITE): '♖',
						(PieceType.BISHOP, Color.WHITE): '♗',
						(PieceType.KNIGHT, Color.WHITE): '♘',
						(PieceType.PAWN, Color.WHITE): '♙',
						(PieceType.KING, Color.BLACK): '♚',
						(PieceType.QUEEN, Color.BLACK): '♛',
						(PieceType.ROOK, Color.BLACK): '♜',
						(PieceType.BISHOP, Color.BLACK): '♝',
						(PieceType.KNIGHT, Color.BLACK): '♞',
						(PieceType.PAWN, Color.BLACK): '♟',
					}
					line.append(symbol.get((piece.piece_type, piece.color), '?'))
				else:
					line.append('.')
			lines.append(f"{8-row} {' '.join(line)}")
		lines.append("  a b c d e f g h")
		return '\n'.join(lines)


# Test code
if __name__ == "__main__":
	board = ChessBoard()
	print("Initial chess board:")
	print(board)
	print(f"\nTotal pieces: {len(board.pieces)}")
	print(f"Turn: {board.turn.value}")
