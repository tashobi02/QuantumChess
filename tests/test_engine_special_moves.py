"""Tests for castling and en passant behavior in the engine."""

import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.engine import ChessEngine
from backend.state import ChessBoard, Color, Piece, PieceType, Position


def _empty_board(turn: Color = Color.WHITE) -> ChessBoard:
	"""Create an empty board suitable for focused rule tests."""
	board = ChessBoard()
	board.pieces = []
	board.turn = turn
	board.move_history = []
	board.move_history_notation = []
	board.captured_pieces = {Color.WHITE: [], Color.BLACK: []}
	board.en_passant_target = None
	board.en_passant_capture_pos = None
	board.is_check = False
	board.is_checkmate = False
	return board


def _add_piece(
	board: ChessBoard,
	piece_type: PieceType,
	color: Color,
	square: str,
	has_moved: bool = False,
) -> Piece:
	"""Place one piece on a board and return it."""
	piece = Piece(piece_type, color, {Position.from_algebraic(square): 1.0})
	piece.has_moved = has_moved
	board.pieces.append(piece)
	return piece


def _play(engine: ChessEngine, from_sq: str, to_sq: str) -> None:
	"""Play one move and assert it succeeds."""
	success = engine.make_move(Position.from_algebraic(from_sq), Position.from_algebraic(to_sq))
	assert success, f"Move failed: {from_sq}->{to_sq}"


def test_kingside_castling_moves_king_and_rook() -> None:
	"""Kingside castling should move both king and rook and use castling notation."""
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "h1")
	_add_piece(board, PieceType.KING, Color.BLACK, "e8")
	engine = ChessEngine(board)
	
	white_king = board.get_piece_at(Position.from_algebraic("e1"))
	assert white_king is not None
	assert Position.from_algebraic("g1") in engine.get_legal_moves(white_king)
	
	assert engine.make_move(Position.from_algebraic("e1"), Position.from_algebraic("g1"))
	
	king_after = board.get_piece_at(Position.from_algebraic("g1"))
	rook_after = board.get_piece_at(Position.from_algebraic("f1"))
	assert king_after is not None and king_after.piece_type == PieceType.KING and king_after.color == Color.WHITE
	assert rook_after is not None and rook_after.piece_type == PieceType.ROOK and rook_after.color == Color.WHITE
	assert board.get_piece_at(Position.from_algebraic("h1")) is None
	assert board.turn == Color.BLACK
	assert board.move_history_notation[-1] == "O-O"


def test_queenside_castling_moves_king_and_rook() -> None:
	"""Queenside castling should move both king and rook and use castling notation."""
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a1")
	_add_piece(board, PieceType.KING, Color.BLACK, "e8")
	engine = ChessEngine(board)
	
	white_king = board.get_piece_at(Position.from_algebraic("e1"))
	assert white_king is not None
	assert Position.from_algebraic("c1") in engine.get_legal_moves(white_king)
	
	assert engine.make_move(Position.from_algebraic("e1"), Position.from_algebraic("c1"))
	
	king_after = board.get_piece_at(Position.from_algebraic("c1"))
	rook_after = board.get_piece_at(Position.from_algebraic("d1"))
	assert king_after is not None and king_after.piece_type == PieceType.KING and king_after.color == Color.WHITE
	assert rook_after is not None and rook_after.piece_type == PieceType.ROOK and rook_after.color == Color.WHITE
	assert board.get_piece_at(Position.from_algebraic("a1")) is None
	assert board.turn == Color.BLACK
	assert board.move_history_notation[-1] == "O-O-O"


def test_castling_is_blocked_if_transit_square_is_attacked() -> None:
	"""Castling is illegal when the king must pass through an attacked square."""
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "h1")
	_add_piece(board, PieceType.KING, Color.BLACK, "a8")
	# Black rook attacks f1, so white cannot castle kingside through f1.
	_add_piece(board, PieceType.ROOK, Color.BLACK, "f8")
	engine = ChessEngine(board)
	
	white_king = board.get_piece_at(Position.from_algebraic("e1"))
	assert white_king is not None
	assert Position.from_algebraic("g1") not in engine.get_legal_moves(white_king)
	assert not engine.make_move(Position.from_algebraic("e1"), Position.from_algebraic("g1"))


def test_en_passant_capture_is_generated_and_executed() -> None:
	"""A just-advanced pawn can be captured en passant on the immediately following move."""
	engine = ChessEngine()
	
	_play(engine, "e2", "e4")
	_play(engine, "a7", "a6")
	_play(engine, "e4", "e5")
	_play(engine, "d7", "d5")
	
	assert engine.board.en_passant_target == Position.from_algebraic("d6")
	assert engine.board.en_passant_capture_pos == Position.from_algebraic("d5")
	
	white_pawn = engine.board.get_piece_at(Position.from_algebraic("e5"))
	assert white_pawn is not None and white_pawn.piece_type == PieceType.PAWN
	assert Position.from_algebraic("d6") in engine.get_legal_moves(white_pawn)
	
	assert engine.make_move(Position.from_algebraic("e5"), Position.from_algebraic("d6"))
	
	capturing_pawn = engine.board.get_piece_at(Position.from_algebraic("d6"))
	assert capturing_pawn is not None and capturing_pawn.color == Color.WHITE
	assert engine.board.get_piece_at(Position.from_algebraic("d5")) is None
	assert engine.board.move_history_notation[-1] == "exd6"
	assert engine.board.turn == Color.BLACK
	assert engine.board.en_passant_target is None
	assert engine.board.en_passant_capture_pos is None
	assert engine.board.captured_pieces[Color.BLACK]
	assert engine.board.captured_pieces[Color.BLACK][-1].piece_type == PieceType.PAWN


def test_en_passant_expires_if_not_taken_immediately() -> None:
	"""En passant rights disappear after one move if the capture is not taken."""
	engine = ChessEngine()
	
	_play(engine, "e2", "e4")
	_play(engine, "a7", "a6")
	_play(engine, "e4", "e5")
	_play(engine, "d7", "d5")
	
	# White declines en passant.
	_play(engine, "h2", "h3")
	
	assert engine.board.en_passant_target is None
	assert engine.board.en_passant_capture_pos is None
	
	white_pawn = engine.board.get_piece_at(Position.from_algebraic("e5"))
	assert white_pawn is not None and white_pawn.piece_type == PieceType.PAWN
	assert Position.from_algebraic("d6") not in engine.get_legal_moves(white_pawn)
