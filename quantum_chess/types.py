from dataclasses import dataclass, field
from typing import Dict, Any, Set


@dataclass
class PieceState:
	id: str
	piece_type: str
	color: str
	distribution: Dict[str, float] = field(default_factory=dict)
	entangled_with: Set[str] = field(default_factory=set)


@dataclass
class BoardSnapshot:
	pieces: Dict[str, Any] = field(default_factory=dict)
