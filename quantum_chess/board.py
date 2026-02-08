from copy import deepcopy
from typing import Dict, List, Optional, Tuple

from .pieces import Piece


FILES = 'abcdefgh'
RANKS = '12345678'


def _in_bounds(x: int, y: int) -> bool:
	return 0 <= x < 8 and 0 <= y < 8


def square_to_coords(sq: str) -> Tuple[int, int]:
	file = FILES.index(sq[0])
	rank = RANKS.index(sq[1])
	return file, rank


def coords_to_square(x: int, y: int) -> str:
	return f"{FILES[x]}{RANKS[y]}"


class Board:
	def __init__(self):
		self.board: Dict[str, Optional[Piece]] = {f + r: None for f in FILES for r in RANKS}
		self.turn = 'white'
		self.en_passant: Optional[str] = None
		self.halfmove_clock = 0
		self.fullmove_number = 1
		self._setup_start_position()

	def _setup_start_position(self):
		# pawns
		for i, f in enumerate(FILES):
			self.board[f + '2'] = Piece(id=f + '2', piece_type='pawn', color='white')
			self.board[f + '7'] = Piece(id=f + '7', piece_type='pawn', color='black')

		placement = [
			('rook', 'a1'), ('knight', 'b1'), ('bishop', 'c1'), ('queen', 'd1'), ('king', 'e1'), ('bishop', 'f1'), ('knight', 'g1'), ('rook', 'h1')
		]
		for ptype, sq in placement:
			self.board[sq] = Piece(id=sq, piece_type=ptype, color='white')
		placement_black = [
			('rook', 'a8'), ('knight', 'b8'), ('bishop', 'c8'), ('queen', 'd8'), ('king', 'e8'), ('bishop', 'f8'), ('knight', 'g8'), ('rook', 'h8')
		]
		for ptype, sq in placement_black:
			self.board[sq] = Piece(id=sq, piece_type=ptype, color='black')

	def get_piece(self, square: str) -> Optional[Piece]:
		return self.board.get(square)

	def set_piece(self, square: str, piece: Optional[Piece]) -> None:
		self.board[square] = piece

	def move(self, from_sq: str, to_sq: str, promotion: Optional[str] = None) -> Dict:
		"""Make a move (convenience): delegates to `make_move` and returns a record.

		This keeps backward-compatibility with previous `move` behavior.
		"""
		undo_rec = self.make_move(from_sq, to_sq, promotion=promotion)
		# return a simplified record similar to previous `move`
		return {
			'from': from_sq,
			'to': to_sq,
			'piece': undo_rec['moved_piece'],
			'captured': undo_rec.get('captured_piece'),
			'special': undo_rec.get('special')
		}

	def make_move(self, from_sq: str, to_sq: str, promotion: Optional[str] = None) -> Dict:
		"""Apply a move in-place and return an undo record capturing minimal state to restore it.

		The undo record should be passed to `undo_move` to revert the move.
		"""
		moving = self.get_piece(from_sq)
		assert moving is not None, "No piece on from_sq"
		target = self.get_piece(to_sq)

		undo = {
			'from': from_sq,
			'to': to_sq,
			'moved_piece': moving,
			'moved_piece_prev_has_moved': moving.has_moved,
			'captured_piece': target,
			'captured_sq': to_sq if target is not None else None,
			'prev_en_passant': self.en_passant,
			'prev_turn': self.turn,
			'prev_halfmove': self.halfmove_clock,
			'prev_fullmove': self.fullmove_number,
			'special': None,
			'promotion_prev_type': None,
		}

		# en-passant capture
		if moving.piece_type == 'pawn' and to_sq == self.en_passant:
			fx, fy = square_to_coords(to_sq)
			dir = -1 if moving.color == 'white' else 1
			cap_sq = coords_to_square(fx, fy + dir)
			undo['captured_piece'] = self.get_piece(cap_sq)
			undo['captured_sq'] = cap_sq
			self.set_piece(cap_sq, None)
			undo['special'] = 'en_passant'

		# castling
		if moving.piece_type == 'king' and abs(square_to_coords(from_sq)[0] - square_to_coords(to_sq)[0]) == 2:
			fx, fy = square_to_coords(from_sq)
			tx, ty = square_to_coords(to_sq)
			if tx > fx:
				rook_from = coords_to_square(7, fy)
				rook_to = coords_to_square(5, fy)
			else:
				rook_from = coords_to_square(0, fy)
				rook_to = coords_to_square(3, fy)
			rook = self.get_piece(rook_from)
			undo['rook_from'] = rook_from
			undo['rook_to'] = rook_to
			undo['rook_moved_piece'] = rook
			undo['rook_moved_prev_has_moved'] = rook.has_moved if rook else None
			self.set_piece(rook_from, None)
			self.set_piece(rook_to, rook)
			if rook:
				rook.has_moved = True
			undo['special'] = 'castling'

		# perform move
		self.set_piece(to_sq, moving)
		self.set_piece(from_sq, None)
		moving.has_moved = True

		# promotion
		if moving.piece_type == 'pawn':
			_, rank = square_to_coords(to_sq)
			if (moving.color == 'white' and rank == 7) or (moving.color == 'black' and rank == 0):
				undo['promotion_prev_type'] = moving.piece_type
				new_type = promotion if promotion else 'queen'
				moving.piece_type = new_type
				undo['special'] = 'promotion'

		# update en_passant target
		self.en_passant = None
		if moving.piece_type == 'pawn':
			fx, fy = square_to_coords(from_sq)
			tx, ty = square_to_coords(to_sq)
			if abs(ty - fy) == 2:
				mid_rank = (fy + ty) // 2
				self.en_passant = coords_to_square(fx, mid_rank)

		# switch turn
		self.turn = 'black' if self.turn == 'white' else 'white'
		return undo

	def undo_move(self, undo: Dict) -> None:
		"""Undo a move previously applied with `make_move`.

		Restores board state to what it was before the move.
		"""
		from_sq = undo['from']
		to_sq = undo['to']
		moving = undo['moved_piece']

		# move piece back
		self.set_piece(from_sq, moving)

		# restore captured piece
		cap = undo.get('captured_piece')
		cap_sq = undo.get('captured_sq')
		if cap is not None and cap_sq is not None:
			self.set_piece(cap_sq, cap)
		else:
			# clear destination if no capture
			self.set_piece(to_sq, None)

		# undo castling rook move
		if undo.get('special') == 'castling' and undo.get('rook_from'):
			rook_from = undo['rook_from']
			rook_to = undo['rook_to']
			rook = undo.get('rook_moved_piece')
			self.set_piece(rook_from, rook)
			self.set_piece(rook_to, None)
			if rook and undo.get('rook_moved_prev_has_moved') is not None:
				rook.has_moved = undo['rook_moved_prev_has_moved']

		# undo promotion
		if undo.get('special') == 'promotion' and undo.get('promotion_prev_type') is not None:
			moving.piece_type = undo['promotion_prev_type']

		# restore moved piece has_moved
		moving.has_moved = undo['moved_piece_prev_has_moved']

		# restore en_passant and turn and clocks
		self.en_passant = undo.get('prev_en_passant')
		self.halfmove_clock = undo.get('prev_halfmove')
		self.fullmove_number = undo.get('prev_fullmove')
		self.turn = undo.get('prev_turn')

	def _attacks_from(self, square: str) -> List[str]:
		"""Return squares attacked by piece on `square` (ignores pins/legality)."""
		p = self.get_piece(square)
		if not p:
			return []
		file_idx, rank_idx = square_to_coords(square)
		moves: List[str] = []
		if p.piece_type == 'pawn':
			dir = 1 if p.color == 'white' else -1
			for dx in (-1, 1):
				nx, ny = file_idx + dx, rank_idx + dir
				if _in_bounds(nx, ny):
					moves.append(coords_to_square(nx, ny))
			return moves
		if p.piece_type == 'knight':
			deltas = [(1,2),(2,1),(-1,2),(-2,1),(1,-2),(2,-1),(-1,-2),(-2,-1)]
			for dx,dy in deltas:
				nx, ny = file_idx+dx, rank_idx+dy
				if _in_bounds(nx, ny):
					moves.append(coords_to_square(nx, ny))
			return moves
		if p.piece_type in ('bishop','rook','queen'):
			directions = []
			if p.piece_type in ('bishop','queen'):
				directions += [(1,1), (1,-1), (-1,1), (-1,-1)]
			if p.piece_type in ('rook','queen'):
				directions += [(1,0), (-1,0), (0,1), (0,-1)]
			for dx, dy in directions:
				nx, ny = file_idx+dx, rank_idx+dy
				while _in_bounds(nx, ny):
					sq = coords_to_square(nx, ny)
					moves.append(sq)
					if self.get_piece(sq) is not None:
						break
					nx += dx; ny += dy
			return moves
		if p.piece_type == 'king':
			for dx in (-1,0,1):
				for dy in (-1,0,1):
					if dx == 0 and dy == 0:
						continue
					nx, ny = file_idx+dx, rank_idx+dy
					if _in_bounds(nx, ny):
						moves.append(coords_to_square(nx, ny))
			# castling squares will be checked elsewhere
			return moves
		return moves

	def is_square_attacked(self, square: str, by_color: str) -> bool:
		for sq, piece in self.board.items():
			if piece and piece.color == by_color:
				if square in self._attacks_from(sq):
					return True
		return False

	def find_king(self, color: str) -> Optional[str]:
		for sq, piece in self.board.items():
			if piece and piece.piece_type == 'king' and piece.color == color:
				return sq
		return None

	def generate_pseudo_legal_moves(self, square: str) -> List[Tuple[str,str]]:
		p = self.get_piece(square)
		if not p:
			return []
		targets = self._attacks_from(square) if p.piece_type != 'pawn' else []
		moves: List[Tuple[str,str]] = []
		if p.piece_type == 'pawn':
			fx, fy = square_to_coords(square)
			dir = 1 if p.color == 'white' else -1
			# single move
			nx, ny = fx, fy + dir
			if _in_bounds(nx, ny) and self.get_piece(coords_to_square(nx, ny)) is None:
				moves.append((square, coords_to_square(nx, ny)))
				# double move
				start_rank = 1 if p.color == 'white' else 6
				nx2, ny2 = fx, fy + 2*dir
				if fy == start_rank and self.get_piece(coords_to_square(nx2, ny2)) is None:
					moves.append((square, coords_to_square(nx2, ny2)))
			# captures
			for dx in (-1,1):
				cx, cy = fx+dx, fy+dir
				if _in_bounds(cx, cy):
					tsq = coords_to_square(cx, cy)
					target = self.get_piece(tsq)
					if target and target.color != p.color:
						moves.append((square, tsq))
					# en-passant
					if tsq == self.en_passant:
						moves.append((square, tsq))
			return moves

		# non-pawn moves
		for t in targets:
			target_piece = self.get_piece(t)
			if target_piece is None or target_piece.color != p.color:
				moves.append((square, t))

		# king castling: add pseudo-move if squares are empty and rook/king unmoved
		if p.piece_type == 'king' and not p.has_moved:
			fx, fy = square_to_coords(square)
			# kingside
			if self.get_piece(coords_to_square(5, fy)) is None and self.get_piece(coords_to_square(6, fy)) is None:
				rook = self.get_piece(coords_to_square(7, fy))
				if rook and rook.piece_type == 'rook' and not rook.has_moved:
					# ensure king not in check, does not pass through attacked squares, and does not land in check
					opponent = 'black' if p.color == 'white' else 'white'
					pass_squares = [coords_to_square(fx, fy), coords_to_square(fx+1, fy), coords_to_square(fx+2, fy)]
					if not any(self.is_square_attacked(sq, opponent) for sq in pass_squares):
						moves.append((square, coords_to_square(6, fy)))
			# queenside
			if self.get_piece(coords_to_square(1, fy)) is None and self.get_piece(coords_to_square(2, fy)) is None and self.get_piece(coords_to_square(3, fy)) is None:
				rook = self.get_piece(coords_to_square(0, fy))
				if rook and rook.piece_type == 'rook' and not rook.has_moved:
					# ensure king not in check, does not pass through attacked squares, and does not land in check
					opponent = 'black' if p.color == 'white' else 'white'
					pass_squares = [coords_to_square(fx, fy), coords_to_square(fx-1, fy), coords_to_square(fx-2, fy)]
					if not any(self.is_square_attacked(sq, opponent) for sq in pass_squares):
						moves.append((square, coords_to_square(2, fy)))

		return moves

	def generate_all_legal_moves(self, color: str) -> List[Tuple[str,str]]:
		moves: List[Tuple[str,str]] = []
		for sq, piece in self.board.items():
			if piece and piece.color == color:
				for mv in self.generate_pseudo_legal_moves(sq):
					# make move and undo on same board to test for king safety (faster than deepcopy)
					try:
						undo = self.make_move(mv[0], mv[1])
					except AssertionError:
						continue
					king_sq = self.find_king(color)
					opponent = 'white' if color == 'black' else 'black'
					if king_sq and not self.is_square_attacked(king_sq, opponent):
						moves.append(mv)
					# revert the move
					self.undo_move(undo)
		return moves

	def is_in_check(self, color: str) -> bool:
		"""Return True if `color`'s king is currently in check."""
		king_sq = self.find_king(color)
		if king_sq is None:
			return False
		opponent = 'white' if color == 'black' else 'black'
		return self.is_square_attacked(king_sq, opponent)

	def is_checkmate(self, color: str) -> bool:
		"""Return True if `color` is checkmated (in check and has no legal moves)."""
		if not self.is_in_check(color):
			return False
		moves = self.generate_all_legal_moves(color)
		return len(moves) == 0

	def is_stalemate(self, color: str) -> bool:
		"""Return True if `color` has no legal moves and is not in check."""
		if self.is_in_check(color):
			return False
		moves = self.generate_all_legal_moves(color)
		return len(moves) == 0

