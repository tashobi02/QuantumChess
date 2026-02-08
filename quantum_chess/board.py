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
	"""Square-centric classical chess Board.

	Representation:
	  - `board`: Dict[square:str] -> Optional[Piece]
	  - `turn`: 'white'|'black'
	  - `en_passant`: optional square where en-passant capture is possible
	"""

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
		"""Make a move; returns a record describing the move.

		This method enforces classical rules: en-passant, castling, promotion.
		It does not validate legality (call `generate_all_legal_moves` first).
		"""
		moving = self.get_piece(from_sq)
		assert moving is not None, "No piece on from_sq"
		target = self.get_piece(to_sq)

		record = {'from': from_sq, 'to': to_sq, 'piece': moving, 'captured': target, 'special': None}

		# en-passant capture
		if moving.piece_type == 'pawn' and to_sq == self.en_passant:
			# capture the pawn behind the en_passant square
			fx, fy = square_to_coords(to_sq)
			dir = -1 if moving.color == 'white' else 1
			cap_sq = coords_to_square(fx, fy + dir)
			record['captured'] = self.get_piece(cap_sq)
			self.set_piece(cap_sq, None)
			record['special'] = 'en_passant'

		# castling
		if moving.piece_type == 'king' and abs(square_to_coords(from_sq)[0] - square_to_coords(to_sq)[0]) == 2:
			# kingside or queenside
			fx, fy = square_to_coords(from_sq)
			tx, ty = square_to_coords(to_sq)
			if tx > fx:
				# kingside
				rook_from = coords_to_square(7, fy)
				rook_to = coords_to_square(5, fy)
			else:
				rook_from = coords_to_square(0, fy)
				rook_to = coords_to_square(3, fy)
			rook = self.get_piece(rook_from)
			self.set_piece(rook_from, None)
			self.set_piece(rook_to, rook)
			if rook:
				rook.has_moved = True
			record['special'] = 'castling'

		# normal capture
		self.set_piece(to_sq, moving)
		self.set_piece(from_sq, None)
		moving.has_moved = True

		# promotion
		if moving.piece_type == 'pawn':
			_, rank = square_to_coords(to_sq)
			if (moving.color == 'white' and rank == 7) or (moving.color == 'black' and rank == 0):
				# auto-queen if not provided
				new_type = promotion if promotion else 'queen'
				moving.piece_type = new_type
				record['special'] = 'promotion'

		# update en_passant target
		self.en_passant = None
		if moving.piece_type == 'pawn':
			fx, fy = square_to_coords(from_sq)
			tx, ty = square_to_coords(to_sq)
			if abs(ty - fy) == 2:
				# mark square behind pawn as en_passant target
				mid_rank = (fy + ty) // 2
				self.en_passant = coords_to_square(fx, mid_rank)

		# switch turn
		self.turn = 'black' if self.turn == 'white' else 'white'
		return record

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
					moves.append((square, coords_to_square(6, fy)))
			# queenside
			if self.get_piece(coords_to_square(1, fy)) is None and self.get_piece(coords_to_square(2, fy)) is None and self.get_piece(coords_to_square(3, fy)) is None:
				rook = self.get_piece(coords_to_square(0, fy))
				if rook and rook.piece_type == 'rook' and not rook.has_moved:
					moves.append((square, coords_to_square(2, fy)))

		return moves

	def generate_all_legal_moves(self, color: str) -> List[Tuple[str,str]]:
		moves: List[Tuple[str,str]] = []
		for sq, piece in self.board.items():
			if piece and piece.color == color:
				for mv in self.generate_pseudo_legal_moves(sq):
					# make move on copy and test for king safety
					copyb = deepcopy(self)
					try:
						copyb.move(mv[0], mv[1])
					except AssertionError:
						continue
					king_sq = copyb.find_king(color)
					if king_sq and not copyb.is_square_attacked(king_sq, 'white' if color == 'black' else 'black'):
						moves.append(mv)
		return moves

