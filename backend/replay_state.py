"""Helpers for serializing board state into replayable JSON snapshots."""

from __future__ import annotations

from typing import Any

from backend.quantum.board import QuantumBoard
from backend.quantum.models import EnPassantState, EntanglementRule
from backend.state import ChessBoard, Color, Piece, PieceType, Position


def _serialize_position(position: Position | None) -> str | None:
	if position is None:
		return None
	return position.to_algebraic()


def _deserialize_position(position: str | None) -> Position | None:
	if position is None:
		return None
	return Position.from_algebraic(position)


def _serialize_piece(piece: Piece) -> dict[str, Any]:
	return {
		"piece_type": piece.piece_type.value,
		"color": piece.color.value,
		"positions": {
			position.to_algebraic(): probability
			for position, probability in piece.positions.items()
		},
		"has_moved": piece.has_moved,
	}


def _deserialize_piece(payload: dict[str, Any]) -> Piece:
	piece = Piece(
		PieceType(payload["piece_type"]),
		Color(payload["color"]),
		{
			Position.from_algebraic(position): probability
			for position, probability in payload["positions"].items()
		},
	)
	piece.has_moved = bool(payload.get("has_moved", False))
	return piece


def serialize_classical_board(board: ChessBoard) -> dict[str, Any]:
	"""Serialize a classical board state into a JSON-friendly payload."""
	return {
		"variant": "classical",
		"turn": board.turn.value,
		"pieces": [_serialize_piece(piece) for piece in board.pieces],
		"move_history": [
			[source.to_algebraic(), target.to_algebraic()]
			for source, target in board.move_history
		],
		"move_history_notation": list(board.move_history_notation),
		"en_passant_target": _serialize_position(board.en_passant_target),
		"en_passant_capture_pos": _serialize_position(board.en_passant_capture_pos),
		"captured_pieces": {
			color.value: [_serialize_piece(piece) for piece in board.captured_pieces[color]]
			for color in (Color.WHITE, Color.BLACK)
		},
		"is_check": board.is_check,
		"is_checkmate": board.is_checkmate,
	}


def deserialize_classical_board(payload: dict[str, Any]) -> ChessBoard:
	"""Restore a classical board from a serialized snapshot."""
	board = ChessBoard()
	board.pieces = [_deserialize_piece(piece) for piece in payload.get("pieces", [])]
	board.turn = Color(payload.get("turn", Color.WHITE.value))
	board.move_history = [
		(
			Position.from_algebraic(source),
			Position.from_algebraic(target),
		)
		for source, target in payload.get("move_history", [])
	]
	board.move_history_notation = list(payload.get("move_history_notation", []))
	board.en_passant_target = _deserialize_position(payload.get("en_passant_target"))
	board.en_passant_capture_pos = _deserialize_position(payload.get("en_passant_capture_pos"))
	board.captured_pieces = {
		Color.WHITE: [
			_deserialize_piece(piece)
			for piece in payload.get("captured_pieces", {}).get(Color.WHITE.value, [])
		],
		Color.BLACK: [
			_deserialize_piece(piece)
			for piece in payload.get("captured_pieces", {}).get(Color.BLACK.value, [])
		],
	}
	board.is_check = bool(payload.get("is_check", False))
	board.is_checkmate = bool(payload.get("is_checkmate", False))
	return board


def serialize_quantum_board(board: QuantumBoard) -> dict[str, Any]:
	"""Serialize a quantum board state into a JSON-friendly payload."""
	return {
		"variant": "quantum",
		"turn": board.turn.value,
		"move_number": board.move_number,
		"move_log": list(board.move_log),
		"winner": board.winner.value if board.winner else None,
		"id_counter": board._id_counter,
		"pieces": [
			{
				"piece_id": piece.piece_id,
				"piece_type": piece.piece_type.value,
				"color": piece.color.value,
				"origin": piece.origin.to_algebraic(),
				"branches": {
					position.to_algebraic(): probability
					for position, probability in piece.branches.items()
				},
				"has_moved": piece.has_moved,
				"promoted_from": piece.promoted_from.value if piece.promoted_from else None,
			}
			for piece in board.pieces.values()
		],
		"entanglement_rules": [
			{
				"trigger_piece_id": rule.trigger_piece_id,
				"trigger_square": rule.trigger_square.to_algebraic(),
				"trigger_present": rule.trigger_present,
				"affected_piece_id": rule.affected_piece_id,
				"affected_square": rule.affected_square.to_algebraic(),
				"reason": rule.reason,
			}
			for rule in board.entanglement_rules
		],
		"en_passant": {
			"target_square": _serialize_position(board.en_passant.target_square),
			"capture_square": _serialize_position(board.en_passant.capture_square),
			"pawn_piece_id": board.en_passant.pawn_piece_id,
		},
	}


def deserialize_quantum_board(payload: dict[str, Any]) -> QuantumBoard:
	"""Restore a quantum board from a serialized snapshot."""
	board = QuantumBoard()
	board.pieces = {}
	board.turn = Color(payload.get("turn", Color.WHITE.value))
	board.move_number = int(payload.get("move_number", 1))
	board.move_log = list(payload.get("move_log", []))
	board.entanglement_rules = []
	board.en_passant = EnPassantState()
	board.winner = Color(payload["winner"]) if payload.get("winner") else None
	board._id_counter = int(payload.get("id_counter", 0))

	for piece_payload in payload.get("pieces", []):
		piece = board.add_piece(
			PieceType(piece_payload["piece_type"]),
			Color(piece_payload["color"]),
			Position.from_algebraic(piece_payload["origin"]),
			piece_id=piece_payload["piece_id"],
			has_moved=bool(piece_payload.get("has_moved", False)),
			branches={
				Position.from_algebraic(position): probability
				for position, probability in piece_payload.get("branches", {}).items()
			},
		)
		if piece_payload.get("promoted_from"):
			piece.promoted_from = PieceType(piece_payload["promoted_from"])

	board.entanglement_rules = [
		EntanglementRule(
			trigger_piece_id=rule_payload["trigger_piece_id"],
			trigger_square=Position.from_algebraic(rule_payload["trigger_square"]),
			trigger_present=bool(rule_payload["trigger_present"]),
			affected_piece_id=rule_payload["affected_piece_id"],
			affected_square=Position.from_algebraic(rule_payload["affected_square"]),
			reason=rule_payload.get("reason", ""),
		)
		for rule_payload in payload.get("entanglement_rules", [])
	]

	en_passant_payload = payload.get("en_passant", {})
	board.en_passant.target_square = _deserialize_position(en_passant_payload.get("target_square"))
	board.en_passant.capture_square = _deserialize_position(en_passant_payload.get("capture_square"))
	board.en_passant.pawn_piece_id = en_passant_payload.get("pawn_piece_id")
	return board
