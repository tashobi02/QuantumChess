"""Turns engine text, stored codes and file names into words for the player. No pygame here."""

import re
from functools import lru_cache
from pathlib import PurePath
from typing import NamedTuple, Optional

from backend.state import Position

_PIECE = r"((?:white|black)_[a-z]+)_[a-h][1-8]_\d+"
_SQUARE = r"([a-h][1-8])"
_BOARD_NAMES = {"ic": "IC", "ncf-board": "NCF"}

# How a match ended, as it follows "won by" and as it follows "Draw:".
WIN_REASONS = {
	"king_existence_zero": "capturing the king",
	"illegal_action": "an illegal move of the other side",
}
DRAW_REASONS = {
	"max_full_moves": "the move limit is reached",
	"threefold_repetition": "the same position came up three times",
	"no_legal_action": "the side to move has no legal move",
}

# Why a capture took nothing, by the engine's message.
_MISSES = {
	"Capture failed at attacker observation.": "No capture: the attacking piece was not there.",
	"Capture failed due to observed blocker on path.": "No capture: the way was blocked.",
	"Defender absent; capture did not succeed.": "No capture: the target was not there.",
}


def miss_reason(message: str) -> str:
	return _MISSES.get(message, "No capture.")


def percent(probability: float) -> str:
	"""0.125 -> 12.5%"""
	return f"{probability * 100:.1f}".rstrip("0").rstrip(".") + "%"


def piece_name(piece) -> str:
	return f"{piece.color.value} {piece.piece_type.value}".title()


def piece_label(piece, square: Position) -> str:
	"""White Knight on b1 (50%)"""
	return f"{piece_name(piece)} on {square.to_algebraic()} ({percent(piece.probability_at(square))})"


def file_title(filename: str) -> str:
	"""blue-marble.jpg -> Blue Marble, wood4.jpg -> Wood 4"""
	stem = PurePath(filename).stem
	return _BOARD_NAMES.get(stem) or re.sub(r"(?<=[a-z])(\d+)", r" \1", stem.replace("-", " ")).title()


class Move(NamedTuple):
	"""A move of the log: its kind, a short text, and the squares it used."""

	kind: str
	text: str
	squares: tuple[Position, ...]


_MOVE_KINDS = {"C": "regular", "X": "capture", "S": "split", "M": "merge", "O": "castle", "SO": "split"}


@lru_cache(maxsize=1024)
def read_move(notation: str) -> Move:
	"""Read one engine notation such as `S:b1->a3|c3`; other text stays as it is."""
	match = re.fullmatch(rf"([A-Z]+):{_SQUARE}(?:->|x|\+){_SQUARE}(?:(?:\||->){_SQUARE})?", notation)
	if match is None or match[1] not in _MOVE_KINDS:
		return Move("other", notation, ())
	kind = _MOVE_KINDS[match[1]]
	names = [name for name in match.groups()[1:] if name]
	if kind == "castle":
		text = "O-O" if names[1][0] == "g" else "O-O-O"
	elif kind == "merge":
		text = f"{names[0]}+{names[1]}-{names[-1]}"
	else:
		text = f"{names[0]}{'x' if kind == 'capture' else '-'}{'/'.join(names[1:])}"
	return Move(kind, text, tuple(Position.from_algebraic(name) for name in names))


def observations(events: list[str]) -> list[tuple[Position, bool]]:
	"""Return every square that was looked at and whether the piece was there."""
	found = (re.search(rf" at {_SQUARE} with p=.* -> (present|absent)\.", str(event)) for event in events)
	return [(Position.from_algebraic(match[1]), match[2] == "present") for match in found if match]


def _name(piece_id: str) -> str:
	return piece_id.replace("_", " ").title()


# Pattern, sign and sentence for each engine event; a sentence of None leaves the event out.
_EVENTS = [(re.compile(pattern), sign, sentence) for pattern, sign, sentence in (
	(rf"Step \d.*: observed {_PIECE} at {_SQUARE} with p=([\d.]+) -> present\.", "present",
		lambda m: f"{_name(m[1])} is on {m[2]}" + _chance_note(m[3])),
	(rf"Step \d.*: observed {_PIECE} at {_SQUARE} with p=([\d.]+) -> absent\.", "absent",
		lambda m: f"{_name(m[1])} is not on {m[2]}" + _chance_note(m[3])),
	(rf"Collapse: {_PIECE} eliminated .*", "capture", lambda m: f"{_name(m[1])} is gone"),
	(r"Collapse: .*|En passant enabled .*", "", None),  # the observation or the board already says it
	(rf"Removed {_PIECE}@{_SQUARE} .*captur.*", "capture", lambda m: f"{_name(m[1])} taken on {m[2]}"),
	(rf"Removed {_PIECE}@{_SQUARE} .*entanglement.*", "", None),  # followed by "Entanglement removed"
	(rf"Entanglement removed {_PIECE}@{_SQUARE} .*", "link", lambda m: f"Entangled: {_name(m[1])} is not on {m[2]}"),
	(rf"Moved branch of {_PIECE} from {_SQUARE} to {_SQUARE}\.", "", lambda m: f"{_name(m[1])} goes from {m[2]} to {m[3]}"),
	(rf"Split {_PIECE} from {_SQUARE} into {_SQUARE} and {_SQUARE} .*", "split",
		lambda m: f"{_name(m[1])} splits from {m[2]} to {m[3]} and {m[4]}"),
	(rf"Merged {_PIECE} branches {_SQUARE} and {_SQUARE} into {_SQUARE}\.", "merge",
		lambda m: f"{_name(m[1])} merges {m[2]} and {m[3]} on {m[4]}"),
	(rf"Implicit merge at {_SQUARE} for {_PIECE}; .* now ([\d.]+)\.", "merge",
		lambda m: f"{_name(m[2])} rejoins on {m[1]} ({percent(float(m[3]))})"),
	(rf"\S+ pass-through split for {_PIECE}: pass=([\d.]+), blocked=([\d.]+)\.", "split",
		lambda m: f"{_name(m[1])} may be blocked: {percent(float(m[2]))} got through, {percent(float(m[3]))} stayed"),
	(rf"Split path {_SQUARE}->{_SQUARE} (?:over|crossed) .*: pass=([\d.]+), blocked=([\d.]+)\.", "split",
		lambda m: f"The way to {m[2]} may be blocked: {percent(float(m[3]))} got through"),
	(rf"Castled king {_SQUARE}->{_SQUARE} and rook .*", "", lambda m: f"King castles to {m[2]}"),
	(rf"Split-castled king (?:in)?to {_SQUARE} and {_SQUARE} .*", "split", lambda m: f"King splits to {m[1]} and {m[2]}, castling"),
	(rf"Auto-promotion: {_PIECE} -> .*", "", lambda m: f"{_name(m[1])} becomes a Queen"),
	(r"Capture path confirmed blocked\.", "absent", lambda m: "The way is blocked"),
	(r"Pawn capture resolved .*", "", lambda m: "Nothing to take, the pawn stays"),
	(r"Defender was removed .*", "", lambda m: "The target is no longer there"),
	(r"Attacker branch collapsed .*", "", lambda m: "The attacking piece does not move"),
)]


def _chance_note(chance: str) -> str:
	return "" if float(chance) >= 0.999 else f" (was {percent(float(chance))})"


def describe_event(event: str) -> Optional[tuple[str, str]]:
	"""Return the sign and sentence for one engine event, or None if it adds nothing."""
	for pattern, sign, sentence in _EVENTS:
		match = pattern.fullmatch(event)
		if match:
			return (sign, sentence(match)) if sentence else None
	return "", re.sub(_PIECE, lambda match: _name(match[1]), event)
