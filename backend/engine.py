"""Chess engine - move generation and validation."""

from typing import List, Optional, Tuple
from backend.state import ChessBoard, Piece, Position, PieceType, Color
import copy


class ChessEngine:
	"""Chess game engine handling move validation and game logic."""
	
	def __init__(self, board: Optional[ChessBoard] = None, track_in_db: bool = False, db=None):
		self.board = board if board else ChessBoard()
		self.promotion_pending = None  # (piece, position) for pawn promotion
		self.board_states: List[ChessBoard] = []  # For undo functionality
		
		# Database tracking
		self.track_in_db = track_in_db
		self.current_game_id: Optional[int] = None
		if track_in_db:
			if db is None:
				from backend.database import get_database
				db = get_database()
			self.db = db
	
	def get_legal_moves(self, piece: Piece) -> List[Position]:
		"""Get all legal moves for a piece."""
		if not piece.primary_position:
			return []
		
		pos = piece.primary_position
		moves = []
		
		# Generate pseudo-legal moves based on piece type
		if piece.piece_type == PieceType.PAWN:
			moves = self._get_pawn_moves(piece, pos)
		elif piece.piece_type == PieceType.KNIGHT:
			moves = self._get_knight_moves(piece, pos)
		elif piece.piece_type == PieceType.BISHOP:
			moves = self._get_bishop_moves(piece, pos)
		elif piece.piece_type == PieceType.ROOK:
			moves = self._get_rook_moves(piece, pos)
		elif piece.piece_type == PieceType.QUEEN:
			moves = self._get_queen_moves(piece, pos)
		elif piece.piece_type == PieceType.KING:
			moves = self._get_king_moves(piece, pos)
		
		# Filter out moves that would leave king in check
		legal_moves = []
		for move in moves:
			if not self._would_be_in_check_after_move(piece, pos, move):
				legal_moves.append(move)
		
		return legal_moves
	
	def _get_pawn_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get pawn moves."""
		moves = []
		direction = -1 if piece.color == Color.WHITE else 1
		
		# Forward one square
		try:
			forward_one = Position(pos.row + direction, pos.col)
			if not self.board.get_piece_at(forward_one):
				moves.append(forward_one)
				
				# Forward two squares from starting position
				if not piece.has_moved:
					forward_two = Position(pos.row + direction * 2, pos.col)
					if not self.board.get_piece_at(forward_two):
						moves.append(forward_two)
		except ValueError:
			pass
		
		# Diagonal captures
		for col_offset in [-1, 1]:
			try:
				capture_pos = Position(pos.row + direction, pos.col + col_offset)
				target = self.board.get_piece_at(capture_pos)
				if target and target.color != piece.color:
					moves.append(capture_pos)
				elif self.board.en_passant_target == capture_pos:
					capture_square = self.board.en_passant_capture_pos
					expected_capture_square = Position(pos.row, pos.col + col_offset)
					if capture_square == expected_capture_square:
						captured_pawn = self.board.get_piece_at(capture_square)
						if captured_pawn and captured_pawn.piece_type == PieceType.PAWN and captured_pawn.color != piece.color:
							moves.append(capture_pos)
			except ValueError:
				pass
		
		return moves
	
	def _get_knight_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get knight moves."""
		moves = []
		knight_offsets = [
			(-2, -1), (-2, 1), (-1, -2), (-1, 2),
			(1, -2), (1, 2), (2, -1), (2, 1)
		]
		
		for row_off, col_off in knight_offsets:
			try:
				new_pos = Position(pos.row + row_off, pos.col + col_off)
				target = self.board.get_piece_at(new_pos)
				if not target or target.color != piece.color:
					moves.append(new_pos)
			except ValueError:
				pass
		
		return moves
	
	def _get_sliding_moves(self, piece: Piece, pos: Position, directions: List[Tuple[int, int]]) -> List[Position]:
		"""Get moves for sliding pieces (bishop, rook, queen)."""
		moves = []
		
		for row_dir, col_dir in directions:
			for distance in range(1, 8):
				try:
					new_pos = Position(pos.row + row_dir * distance, pos.col + col_dir * distance)
					target = self.board.get_piece_at(new_pos)
					
					if not target:
						moves.append(new_pos)
					elif target.color != piece.color:
						moves.append(new_pos)
						break  # Can't move past a capture
					else:
						break  # Can't move past own piece
				except ValueError:
					break  # Off the board
		
		return moves
	
	def _get_bishop_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get bishop moves."""
		diagonals = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
		return self._get_sliding_moves(piece, pos, diagonals)
	
	def _get_rook_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get rook moves."""
		straights = [(-1, 0), (1, 0), (0, -1), (0, 1)]
		return self._get_sliding_moves(piece, pos, straights)
	
	def _get_queen_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get queen moves."""
		all_directions = [
			(-1, -1), (-1, 0), (-1, 1),
			(0, -1),           (0, 1),
			(1, -1),  (1, 0),  (1, 1)
		]
		return self._get_sliding_moves(piece, pos, all_directions)
	
	def _get_king_moves(self, piece: Piece, pos: Position, include_castling: bool = True) -> List[Position]:
		"""Get king moves."""
		moves = []
		king_offsets = [
			(-1, -1), (-1, 0), (-1, 1),
			(0, -1),           (0, 1),
			(1, -1),  (1, 0),  (1, 1)
		]
		
		for row_off, col_off in king_offsets:
			try:
				new_pos = Position(pos.row + row_off, pos.col + col_off)
				target = self.board.get_piece_at(new_pos)
				if not target or target.color != piece.color:
					moves.append(new_pos)
			except ValueError:
				pass
		
		if include_castling:
			moves.extend(self._get_castling_moves(piece, pos))
		
		return moves

	def _get_castling_moves(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get castling destinations for a king, if legal."""
		if piece.piece_type != PieceType.KING or piece.has_moved:
			return []
		
		enemy_color = Color.BLACK if piece.color == Color.WHITE else Color.WHITE
		if self.is_in_check(piece.color):
			return []
		
		moves = []
		castling_sides = [
			# Kingside: rook on h-file, king lands on g-file.
			(7, [5, 6], [5, 6], 6),
			# Queenside: rook on a-file, king lands on c-file.
			(0, [1, 2, 3], [3, 2], 2),
		]
		
		for rook_col, empty_cols, king_path_cols, king_target_col in castling_sides:
			rook_pos = Position(pos.row, rook_col)
			rook = self.board.get_piece_at(rook_pos)
			if not rook or rook.piece_type != PieceType.ROOK or rook.color != piece.color or rook.has_moved:
				continue
			
			if any(self.board.get_piece_at(Position(pos.row, col)) for col in empty_cols):
				continue
			
			if any(self._is_position_under_attack(Position(pos.row, col), enemy_color) for col in king_path_cols):
				continue
			
			moves.append(Position(pos.row, king_target_col))
		
		return moves

	def _is_castling_move(self, piece: Piece, from_pos: Position, to_pos: Position) -> bool:
		"""Check if this move is castling."""
		return (
			piece.piece_type == PieceType.KING
			and from_pos.row == to_pos.row
			and abs(from_pos.col - to_pos.col) == 2
		)

	def _get_castling_rook_move(self, from_pos: Position, to_pos: Position) -> Optional[Tuple[Position, Position]]:
		"""Return rook start/end squares for a castling move."""
		if to_pos.col == 6:
			return Position(from_pos.row, 7), Position(from_pos.row, 5)
		if to_pos.col == 2:
			return Position(from_pos.row, 0), Position(from_pos.row, 3)
		return None

	def _is_en_passant_move(
		self,
		piece: Piece,
		from_pos: Position,
		to_pos: Position,
		board: Optional[ChessBoard] = None,
	) -> bool:
		"""Check if this move is an en passant capture."""
		if piece.piece_type != PieceType.PAWN:
			return False
		
		target_board = board if board else self.board
		if target_board.en_passant_target != to_pos:
			return False
		
		if abs(from_pos.col - to_pos.col) != 1:
			return False
		
		# En passant destination square must be empty.
		if target_board.get_piece_at(to_pos):
			return False
		
		capture_square = target_board.en_passant_capture_pos
		if not capture_square or capture_square != Position(from_pos.row, to_pos.col):
			return False
		
		captured_pawn = target_board.get_piece_at(capture_square)
		return bool(captured_pawn and captured_pawn.piece_type == PieceType.PAWN and captured_pawn.color != piece.color)

	def _update_en_passant_state(self, piece: Piece, from_pos: Position, to_pos: Position) -> None:
		"""Update en passant availability after a committed move."""
		self.board.en_passant_target = None
		self.board.en_passant_capture_pos = None
		
		if piece.piece_type == PieceType.PAWN and abs(from_pos.row - to_pos.row) == 2:
			# Square passed over by a two-square pawn advance.
			self.board.en_passant_target = Position((from_pos.row + to_pos.row) // 2, from_pos.col)
			# Square of the pawn that is capturable en passant.
			self.board.en_passant_capture_pos = to_pos
	
	def is_valid_move(self, piece: Piece, target: Position) -> bool:
		"""Check if a move is valid for the given piece."""
		return target in self.get_legal_moves(piece)
	
	def _find_king(self, color: Color) -> Optional[Position]:
		"""Find the king of the given color."""
		for piece in self.board.pieces:
			if piece.piece_type == PieceType.KING and piece.color == color:
				return piece.primary_position
		return None
	
	def _is_position_under_attack(self, position: Position, by_color: Color) -> bool:
		"""Check if a position is under attack by pieces of the given color."""
		for piece in self.board.pieces:
			if piece.color != by_color:
				continue
			
			pos = piece.primary_position
			if not pos:
				continue
			
			# Get pseudo-legal moves (without check filtering)
			if piece.piece_type == PieceType.PAWN:
				moves = self._get_pawn_attacks(piece, pos)
			elif piece.piece_type == PieceType.KNIGHT:
				moves = self._get_knight_moves(piece, pos)
			elif piece.piece_type == PieceType.BISHOP:
				moves = self._get_bishop_moves(piece, pos)
			elif piece.piece_type == PieceType.ROOK:
				moves = self._get_rook_moves(piece, pos)
			elif piece.piece_type == PieceType.QUEEN:
				moves = self._get_queen_moves(piece, pos)
			elif piece.piece_type == PieceType.KING:
				# Castling does not create attack squares.
				moves = self._get_king_moves(piece, pos, include_castling=False)
			else:
				moves = []
			
			if position in moves:
				return True
		
		return False
	
	def _get_pawn_attacks(self, piece: Piece, pos: Position) -> List[Position]:
		"""Get pawn attack squares (diagonal only)."""
		moves = []
		direction = -1 if piece.color == Color.WHITE else 1
		
		for col_offset in [-1, 1]:
			try:
				capture_pos = Position(pos.row + direction, pos.col + col_offset)
				moves.append(capture_pos)
			except ValueError:
				pass
		
		return moves
	
	def is_in_check(self, color: Color) -> bool:
		"""Check if the given color's king is in check."""
		king_pos = self._find_king(color)
		if not king_pos:
			return False
		
		enemy_color = Color.BLACK if color == Color.WHITE else Color.WHITE
		return self._is_position_under_attack(king_pos, enemy_color)
	
	def _would_be_in_check_after_move(self, piece: Piece, from_pos: Position, to_pos: Position) -> bool:
		"""Check if making a move would leave the king in check."""
		# Make a temporary copy of the board
		temp_board = copy.deepcopy(self.board)
		temp_engine = ChessEngine(temp_board)
		
		# Find the corresponding piece in the temp board
		temp_piece = temp_board.get_piece_at(from_pos)
		if not temp_piece:
			return True
		
		is_castling = temp_engine._is_castling_move(temp_piece, from_pos, to_pos)
		is_en_passant = temp_engine._is_en_passant_move(temp_piece, from_pos, to_pos, temp_board)
		
		# Remove captured piece if any
		captured = None
		if is_en_passant:
			capture_square = temp_board.en_passant_capture_pos
			if capture_square:
				captured = temp_board.get_piece_at(capture_square)
		else:
			captured = temp_board.get_piece_at(to_pos)
		
		if captured:
			temp_board.pieces.remove(captured)
		
		# Make the move
		temp_piece.positions = {to_pos: 1.0}
		
		if is_castling:
			rook_move = temp_engine._get_castling_rook_move(from_pos, to_pos)
			if rook_move:
				rook_from, rook_to = rook_move
				rook = temp_board.get_piece_at(rook_from)
				if rook and rook.piece_type == PieceType.ROOK and rook.color == temp_piece.color:
					rook.positions = {rook_to: 1.0}
		
		# En passant state is reset unless the current move is a two-square pawn push.
		temp_board.en_passant_target = None
		temp_board.en_passant_capture_pos = None
		if temp_piece.piece_type == PieceType.PAWN and abs(from_pos.row - to_pos.row) == 2:
			temp_board.en_passant_target = Position((from_pos.row + to_pos.row) // 2, from_pos.col)
			temp_board.en_passant_capture_pos = to_pos
		
		# Check if in check
		return temp_engine.is_in_check(piece.color)
	
	def has_legal_moves(self, color: Color) -> bool:
		"""Check if the given color has any legal moves."""
		for piece in self.board.pieces:
			if piece.color == color:
				if self.get_legal_moves(piece):
					return True
		return False
	
	def is_checkmate(self, color: Color) -> bool:
		"""Check if the given color is in checkmate."""
		return self.is_in_check(color) and not self.has_legal_moves(color)
	
	def is_stalemate(self, color: Color) -> bool:
		"""Check if the given color is in stalemate."""
		return not self.is_in_check(color) and not self.has_legal_moves(color)
	
	def promote_pawn(self, piece_type: PieceType) -> bool:
		"""Promote the pending pawn to the given piece type."""
		if not self.promotion_pending:
			return False
		
		piece, position = self.promotion_pending
		from_pos = None
		
		# Find the from position from the last board state
		if self.board_states:
			last_state = self.board_states[-1]
			for old_piece in last_state.pieces:
				if old_piece.piece_type == PieceType.PAWN and old_piece.color == piece.color:
					old_pos = old_piece.primary_position
					if old_pos and old_pos != position:
						# Check if this pawn could have moved to the promotion square
						if abs(old_pos.col - position.col) <= 1:
							from_pos = old_pos
							break
		
		# Update the piece type
		piece.piece_type = piece_type
		
		# Generate move notation with promotion
		if from_pos:
			piece_symbols = {
				PieceType.QUEEN: 'Q',
				PieceType.ROOK: 'R',
				PieceType.BISHOP: 'B',
				PieceType.KNIGHT: 'N'
			}
			to_sq = position.to_algebraic()
			from_sq = from_pos.to_algebraic()
			symbol = piece_symbols.get(piece_type, 'Q')
			move_notation = f"{from_sq}-{to_sq}={symbol}"
			
			# Record move
			if from_pos:
				self.board.move_history.append((from_pos, position))
			self.board.move_history_notation.append(move_notation)
		
		# Clear promotion state
		self.promotion_pending = None
		
		return True
	
	def make_move(self, from_pos: Position, to_pos: Position) -> bool:
		"""
		Make a move on the board.
		Returns True if move was successful, False otherwise.
		"""
		piece = self.board.get_piece_at(from_pos)
		if not piece:
			return False
		
		if piece.color != self.board.turn:
			return False
		
		if not self.is_valid_move(piece, to_pos):
			return False
		
		is_castling = self._is_castling_move(piece, from_pos, to_pos)
		is_en_passant = self._is_en_passant_move(piece, from_pos, to_pos)
		rook = None
		rook_to = None
		if is_castling:
			rook_move = self._get_castling_rook_move(from_pos, to_pos)
			if not rook_move:
				return False
			
			rook_from, rook_to = rook_move
			rook = self.board.get_piece_at(rook_from)
			if not rook or rook.piece_type != PieceType.ROOK or rook.color != piece.color:
				return False
		
		# Save current state for undo
		self.board_states.append(copy.deepcopy(self.board))
		
		# Remove captured piece if any
		captured = None
		if is_en_passant:
			capture_square = self.board.en_passant_capture_pos
			if capture_square:
				captured = self.board.get_piece_at(capture_square)
		else:
			captured = self.board.get_piece_at(to_pos)
		
		if captured:
			self.board.pieces.remove(captured)
			# Add to captured pieces list
			self.board.captured_pieces[captured.color].append(captured)
		
		# Update piece position
		piece.positions = {to_pos: 1.0}
		piece.has_moved = True
		
		if is_castling and rook and rook_to:
			rook.positions = {rook_to: 1.0}
			rook.has_moved = True
		
		# Update en passant state for the move that just happened.
		self._update_en_passant_state(piece, from_pos, to_pos)
		
		# Generate move notation after we know special-move context.
		move_notation = self._generate_move_notation(
			piece,
			from_pos,
			to_pos,
			is_capture=bool(captured),
			is_castling=is_castling,
		)
		
		# Check for pawn promotion
		if piece.piece_type == PieceType.PAWN:
			if (piece.color == Color.WHITE and to_pos.row == 0) or \
			   (piece.color == Color.BLACK and to_pos.row == 7):
				self.promotion_pending = (piece, to_pos)
				# Don't switch turn yet - wait for promotion
				# Don't add move notation yet either
				return True
		
		# Record move
		self.board.move_history.append((from_pos, to_pos))
		self.board.move_history_notation.append(move_notation)

		# Compute post-move state for the side that is about to play.
		next_turn = Color.BLACK if self.board.turn == Color.WHITE else Color.WHITE
		is_check = self.is_in_check(next_turn)
		is_checkmate = self.is_checkmate(next_turn) if is_check else False
		
		# Record in database if tracking
		if self.track_in_db and self.current_game_id is not None:
			self._record_move_in_db(
				from_pos,
				to_pos,
				piece,
				captured,
				move_notation,
				is_check,
				is_checkmate,
			)
		
		# Switch turn
		self.board.turn = next_turn
		
		# Update check and checkmate status
		self.board.is_check = is_check
		self.board.is_checkmate = is_checkmate
		
		return True
	
	def _generate_move_notation(
		self,
		piece: Piece,
		from_pos: Position,
		to_pos: Position,
		is_capture: Optional[bool] = None,
		is_castling: bool = False,
	) -> str:
		"""Generate algebraic notation for a move."""
		if is_castling:
			return "O-O" if to_pos.col == 6 else "O-O-O"
		
		piece_symbols = {
			PieceType.KING: 'K',
			PieceType.QUEEN: 'Q',
			PieceType.ROOK: 'R',
			PieceType.BISHOP: 'B',
			PieceType.KNIGHT: 'N',
			PieceType.PAWN: ''
		}
		
		symbol = piece_symbols.get(piece.piece_type, '')
		from_sq = from_pos.to_algebraic()
		to_sq = to_pos.to_algebraic()
		if is_capture is None:
			is_capture = bool(self.board.get_piece_at(to_pos))
		capture_marker = 'x' if is_capture else '-'
		
		# For pawns, include file letter if capturing
		if piece.piece_type == PieceType.PAWN and is_capture:
			return f"{from_sq[0]}{capture_marker}{to_sq}"
		
		return f"{symbol}{from_sq}{capture_marker}{to_sq}"
	
	def undo_move(self) -> bool:
		"""
		Undo the last move.
		Returns True if successful, False if no moves to undo.
		"""
		if not self.board_states:
			return False
		
		# Restore previous board state
		self.board = self.board_states.pop()
		self.promotion_pending = None
		
		return True
	
	def can_undo(self) -> bool:
		"""Check if there are moves that can be undone."""
		return len(self.board_states) > 0
	
	# ============ DATABASE INTEGRATION ============
	
	def start_tracked_game(self, white_player: str = "Player 1", black_player: str = "Player 2"):
		"""Start a new game tracked in the database.
		
		Args:
			white_player: Name of white player
			black_player: Name of black player
		"""
		if self.track_in_db:
			self.current_game_id = self.db.start_game(white_player, black_player)
	
	def complete_tracked_game(self, duration_seconds: int, notes: Optional[str] = None):
		"""Complete the current tracked game.
		
		Args:
			duration_seconds: Game duration in seconds
			notes: Optional notes about the game
		"""
		if not self.track_in_db or self.current_game_id is None:
			return
		
		# Determine winner and result type
		winner = None
		result_type = "incomplete"
		
		if self.board.is_checkmate:
			# Winner is opposite of current turn (since current turn is in checkmate)
			winner = 'white' if self.board.turn == Color.BLACK else 'black'
			result_type = "checkmate"
		elif self.is_stalemate(self.board.turn):
			winner = None
			result_type = "stalemate"
		
		total_moves = len(self.board.move_history)
		
		self.db.complete_game(
			self.current_game_id,
			winner,
			result_type,
			total_moves,
			duration_seconds,
			notes
		)
	
	def _record_move_in_db(
		self,
		from_pos: Position,
		to_pos: Position,
		piece: Piece,
		captured: Optional[Piece],
		move_notation: str,
		is_check: bool,
		is_checkmate: bool,
	):
		"""Record a move in the database.
		
		Args:
			from_pos: Starting position
			to_pos: Ending position
			piece: Piece that moved
			captured: Captured piece, if any
			move_notation: Algebraic notation of the move
			is_check: Whether this move gives check
			is_checkmate: Whether this move gives checkmate
		"""
		if not self.track_in_db or self.current_game_id is None:
			return
		
		move_number = len(self.board.move_history)
		color = 'white' if piece.color == Color.WHITE else 'black'
		captured_piece = captured.piece_type.value if captured else None
		
		self.db.record_move(
			self.current_game_id,
			move_number,
			color,
			move_notation,
			from_pos.to_algebraic(),
			to_pos.to_algebraic(),
			piece.piece_type.value,
			captured_piece,
			is_check,
			is_checkmate,
		)
