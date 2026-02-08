from dataclasses import dataclass
from typing import Optional


@dataclass
class Piece:
	id: str
	piece_type: str  # 'pawn','knight','bishop','rook','queen','king'
	color: str  # 'white' or 'black'
	has_moved: bool = False

	def symbol(self) -> str:
		symbols = {
			'pawn': 'P',
			'knight': 'N',
			'bishop': 'B',
			'rook': 'R',
			'queen': 'Q',
			'king': 'K',
		}
		s = symbols.get(self.piece_type, '?')
		return s if self.color == 'white' else s.lower()
