"""Tests for the quantum AI action enumeration and simulation runner."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import (
	MatchConfig,
	SimulationRunner,
	automated_controller_keys,
	build_controller,
	enumerate_legal_actions,
)
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType, Position


def _empty_board(turn: Color = Color.WHITE) -> QuantumBoard:
	board = QuantumBoard()
	board.pieces = {}
	board.turn = turn
	board.move_number = 1
	board.move_log = []
	board.entanglement_rules = []
	board.en_passant.clear()
	board.winner = None
	return board


def _add_piece(
	board: QuantumBoard,
	piece_type: PieceType,
	color: Color,
	square: str,
	*,
	piece_id: str,
	branches: dict[Position, float] | None = None,
	has_moved: bool = False,
):
	if branches is None:
		branches = {Position.from_algebraic(square): 1.0}
	return board.add_piece(
		piece_type,
		color,
		Position.from_algebraic(square),
		piece_id=piece_id,
		has_moved=has_moved,
		branches=branches,
	)


def test_enumerator_includes_castling_split_castling_and_merge() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wra")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wrh")
	_add_piece(
		board,
		PieceType.KNIGHT,
		Color.WHITE,
		"b1",
		piece_id="wn",
		branches={
			Position.from_algebraic("b1"): 0.5,
			Position.from_algebraic("c3"): 0.5,
		},
	)
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
	engine = QuantumChessEngine(board)

	actions = enumerate_legal_actions(engine)

	assert any(
		action.piece_id == "wk"
		and action.action_kind.value == "regular"
		and action.target == Position.from_algebraic("g1")
		for action in actions
	)
	assert any(
		action.piece_id == "wk"
		and action.action_kind.value == "split"
		and {square.to_algebraic() for square in action.target_squares()} == {"d1", "g1"}
		for action in actions
	)
	assert any(
		action.piece_id == "wn"
		and action.action_kind.value == "merge"
		and {square.to_algebraic() for square in action.source_squares()} == {"b1", "c3"}
		and action.target == Position.from_algebraic("b1")
		for action in actions
	)


def test_enumerator_includes_pass_through_en_passant_and_promotion_actions() -> None:
	pass_board = _empty_board()
	_add_piece(pass_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(pass_board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
	_add_piece(pass_board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr")
	_add_piece(
		pass_board,
		PieceType.KNIGHT,
		Color.BLACK,
		"a2",
		piece_id="bn",
		branches={
			Position.from_algebraic("a2"): 0.5,
			Position.from_algebraic("h8"): 0.5,
		},
	)
	pass_actions = enumerate_legal_actions(QuantumChessEngine(pass_board))
	assert any(
		action.piece_id == "wr"
		and action.action_kind.value == "regular"
		and action.target == Position.from_algebraic("a4")
		for action in pass_actions
	)

	en_passant_board = _empty_board()
	_add_piece(en_passant_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(en_passant_board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
	_add_piece(en_passant_board, PieceType.PAWN, Color.WHITE, "e5", piece_id="wp")
	_add_piece(en_passant_board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp")
	en_passant_board.en_passant.target_square = Position.from_algebraic("d6")
	en_passant_board.en_passant.capture_square = Position.from_algebraic("d5")
	en_passant_board.en_passant.pawn_piece_id = "bp"
	en_passant_actions = enumerate_legal_actions(QuantumChessEngine(en_passant_board))
	assert any(
		action.piece_id == "wp"
		and action.is_capture
		and action.target == Position.from_algebraic("d6")
		for action in en_passant_actions
	)

	promotion_board = _empty_board()
	_add_piece(promotion_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(promotion_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(promotion_board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	promotion_actions = enumerate_legal_actions(QuantumChessEngine(promotion_board))
	assert any(
		action.piece_id == "wp"
		and action.action_kind.value == "regular"
		and action.target == Position.from_algebraic("a8")
		for action in promotion_actions
	)


def test_simulation_runner_is_seed_reproducible() -> None:
	config = MatchConfig(
		white_controller_key="random_v1",
		black_controller_key="random_v1",
		seed=17,
		max_full_moves=4,
	)
	first = SimulationRunner(config).run()
	second = SimulationRunner(config).run()

	assert first.result_type == second.result_type
	assert first.winner == second.winner
	assert [record.notation for record in first.action_records] == [
		record.notation for record in second.action_records
	]


def test_simulation_runner_detects_no_legal_actions() -> None:
	board = _empty_board(turn=Color.WHITE)
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
	engine = QuantumChessEngine(board)
	runner = SimulationRunner(
		MatchConfig(
			white_controller_key="random_v1",
			black_controller_key="random_v1",
			seed=99,
		),
		engine=engine,
	)

	result = runner.refresh_state()
	assert result is not None
	assert result.result_type == "no_legal_action"
	assert result.winner is None


def test_illegal_bot_actions_are_converted_into_losses() -> None:
	class BadController:
		def __init__(self):
			self.agent_identity = type("Agent", (), {"kind": "bot", "name": "Broken Bot"})()

		def choose_action(self, engine, legal_actions):
			return type(
				"Decision",
				(),
				{
					"action": legal_actions[0].__class__(
						action_kind=legal_actions[0].action_kind,
						piece_id="missing_piece",
						source=legal_actions[0].source,
						target=legal_actions[0].target,
						secondary=legal_actions[0].secondary,
						is_capture=legal_actions[0].is_capture,
					),
					"decision_time_ms": 0.0,
					"chosen_score": None,
				},
			)()

	config = MatchConfig(
		white_controller_key="random_v1",
		black_controller_key="random_v1",
		seed=13,
		max_full_moves=2,
	)
	runner = SimulationRunner(config)
	runner.white_controller = BadController()
	result = runner.step()

	assert result.result_type == "illegal_action"
	assert result.winner == Color.BLACK


def test_heuristic_bot_prefers_promotion() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	controller = build_controller("heuristic_v1", Color.WHITE, seed=5)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")


def test_automated_controller_catalog_includes_heuristic_v2() -> None:
	keys = automated_controller_keys()
	assert "heuristic_v2" in keys


def test_heuristic_v2_prefers_promotion() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	controller = build_controller("heuristic_v2", Color.WHITE, seed=5, move_time_limit_ms=200)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")


def test_automated_controller_catalog_includes_mcts_v1() -> None:
	keys = automated_controller_keys()
	assert "mcts_v1" in keys


def test_mcts_v1_prefers_promotion() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	controller = build_controller("mcts_v1", Color.WHITE, seed=5, move_time_limit_ms=280)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")
	assert decision.diagnostics.get("progressive_widening") is True


def run_all_tests():
	"""Run the AI simulation tests."""
	test_enumerator_includes_castling_split_castling_and_merge()
	test_enumerator_includes_pass_through_en_passant_and_promotion_actions()
	test_simulation_runner_is_seed_reproducible()
	test_simulation_runner_detects_no_legal_actions()
	test_illegal_bot_actions_are_converted_into_losses()
	test_heuristic_bot_prefers_promotion()
	test_automated_controller_catalog_includes_heuristic_v2()
	test_heuristic_v2_prefers_promotion()
	test_automated_controller_catalog_includes_mcts_v1()
	test_mcts_v1_prefers_promotion()
	return True


if __name__ == "__main__":
	run_all_tests()
