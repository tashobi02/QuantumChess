"""Characterization tests for the retained board evaluation helpers."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai.actions import enumerate_legal_actions
from backend.ai.evaluation import (
	capture_pressure_from_actions,
	expected_capture_value,
	king_threat_from_actions,
	score_position,
)
from backend.ai.models import ActionKind, BotAction
from backend.quantum import RandomBernoulliSampler
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType, Position


def _engine(pieces, turn: Color = Color.WHITE) -> QuantumChessEngine:
	board = QuantumBoard()
	board.pieces = {}
	board.turn = turn
	board.move_number = 1
	board.move_log = []
	board.entanglement_rules = []
	board.en_passant.clear()
	board.winner = None
	for piece_type, color, square, piece_id in pieces:
		board.add_piece(
			piece_type,
			color,
			Position.from_algebraic(square),
			piece_id=piece_id,
			has_moved=False,
			branches={Position.from_algebraic(square): 1.0},
		)
	return QuantumChessEngine(board, sampler=RandomBernoulliSampler(seed=0))


def _rook_vs_king_engine() -> QuantumChessEngine:
	return _engine(
		[
			(PieceType.KING, Color.WHITE, "e1", "wk"),
			(PieceType.ROOK, Color.WHITE, "a1", "wr"),
			(PieceType.KING, Color.BLACK, "a8", "bk"),
		]
	)


def _capture(piece_id: str, source: str, target: str) -> BotAction:
	return BotAction(
		action_kind=ActionKind.REGULAR,
		piece_id=piece_id,
		source=Position.from_algebraic(source),
		target=Position.from_algebraic(target),
		is_capture=True,
	)


def test_score_position_terminal_winner_values():
	engine = _rook_vs_king_engine()

	engine.board.winner = Color.WHITE
	assert score_position(engine, Color.WHITE) == 100000.0
	assert score_position(engine, Color.BLACK) == -100000.0

	engine.board.winner = Color.BLACK
	assert score_position(engine, Color.WHITE) == -100000.0
	assert score_position(engine, Color.BLACK) == 100000.0


def test_king_threat_from_actions_sums_king_probability_over_captures():
	engine = _rook_vs_king_engine()
	capture = _capture("wr", "a1", "a8")

	assert king_threat_from_actions(engine, [capture], defender_color=Color.BLACK) == 1.0
	assert king_threat_from_actions(engine, [capture, capture], defender_color=Color.BLACK) == 2.0
	# Wrong defender color finds no king on the target square.
	assert king_threat_from_actions(engine, [capture], defender_color=Color.WHITE) == 0.0
	assert king_threat_from_actions(engine, [], defender_color=Color.BLACK) == 0.0


def test_king_threat_from_enumerated_actions_sees_clear_file():
	engine = _rook_vs_king_engine()
	actions = enumerate_legal_actions(engine, color=Color.WHITE)

	assert king_threat_from_actions(engine, actions, defender_color=Color.BLACK) == 1.0
	assert king_threat_from_actions(engine, actions, defender_color=Color.WHITE) == 0.0


def test_expected_capture_value_is_zero_for_non_capture_actions():
	engine = _rook_vs_king_engine()
	quiet = BotAction(
		action_kind=ActionKind.REGULAR,
		piece_id="wr",
		source=Position.from_algebraic("a1"),
		target=Position.from_algebraic("a7"),
		is_capture=False,
	)

	assert expected_capture_value(engine, quiet, Color.WHITE) == 0.0


def test_expected_capture_value_and_pressure_for_capture():
	engine = _rook_vs_king_engine()
	capture = _capture("wr", "a1", "a8")

	assert expected_capture_value(engine, capture, Color.WHITE) == 100.0
	assert capture_pressure_from_actions(engine, [capture, capture], defender_color=Color.BLACK) == 100.0


def test_score_position_is_repeatable_on_fixed_position():
	engine = _engine(
		[
			(PieceType.KING, Color.WHITE, "e1", "wk"),
			(PieceType.ROOK, Color.WHITE, "a1", "wr"),
			(PieceType.PAWN, Color.WHITE, "d4", "wp"),
			(PieceType.KING, Color.BLACK, "e8", "bk"),
			(PieceType.KNIGHT, Color.BLACK, "c6", "bn"),
		]
	)

	first = score_position(engine, Color.WHITE)
	second = score_position(engine, Color.WHITE)
	third = score_position(engine, Color.WHITE)

	assert first == second == third
	assert score_position(engine, Color.BLACK) == score_position(engine, Color.BLACK)
