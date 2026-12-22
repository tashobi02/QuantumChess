"""Tests for the quantum AI action enumeration and simulation runner."""

import contextlib
import io
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import (
	MatchConfig,
	SimulationRunner,
	automated_controller_keys,
	build_controller,
	enumerate_legal_actions,
)
from backend.ai.actions import apply_action
from backend.ai.evaluation import opponent_color, score_position
from backend.ai.models import BotAction, BotDecision
from backend.database import GameDatabase
from backend.quantum import RandomBernoulliSampler
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.state import Color, PieceType, Position
from frontend.cli import _build_parser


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


def _strict_two_ply_worst_case_score(
	engine: QuantumChessEngine,
	action,
	*,
	color: Color,
) -> float:
	opponent = opponent_color(color)
	root_engine = QuantumChessEngine(
		board=engine.board.copy(),
		sampler=RandomBernoulliSampler(seed=0),
	)
	root_outcome = apply_action(root_engine, action)
	if not root_outcome.success:
		return -100000.0

	replies = enumerate_legal_actions(root_engine, color=opponent)
	if not replies:
		return score_position(root_engine, color)

	worst_reply = float("inf")
	has_successful_reply = False
	for reply in replies:
		reply_engine = QuantumChessEngine(
			board=root_engine.board.copy(),
			sampler=RandomBernoulliSampler(seed=0),
		)
		reply_outcome = apply_action(reply_engine, reply)
		if not reply_outcome.success:
			continue
		has_successful_reply = True
		worst_reply = min(worst_reply, score_position(reply_engine, color))

	if not has_successful_reply:
		return score_position(root_engine, color)
	return worst_reply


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


def test_automated_controller_catalog_exposes_public_bots() -> None:
	keys = automated_controller_keys()
	assert keys == ["heuristic_v2", "simple_minimax_v1"]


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


def test_heuristic_v2_matches_strict_maximin() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "e2", piece_id="wp")
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.BLACK, "d3", piece_id="bp")

	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	controller = build_controller("heuristic_v2", Color.WHITE, seed=7, move_time_limit_ms=None)
	decision = controller.choose_action(engine, actions)

	scored_actions = [
		(_strict_two_ply_worst_case_score(engine, action, color=Color.WHITE), action)
		for action in actions
	]
	scored_actions.sort(key=lambda item: (item[0], item[1].short_label()), reverse=True)
	expected_score, expected_action = scored_actions[0]

	assert decision.action == expected_action
	assert decision.chosen_score is not None
	assert abs(decision.chosen_score - expected_score) <= 1e-6
	assert decision.diagnostics.get("search_mode") == "maximin_2ply"


def test_simple_minimax_prefers_promotion() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=11, move_time_limit_ms=30000)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")
	assert decision.diagnostics.get("search_mode") == "simple_minimax_2ply"


def test_simple_minimax_considers_all_action_types() -> None:
	"""Bot now evaluates regular, split, and merge moves — not only regular."""
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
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

	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	assert any(action.action_kind.value == "split" for action in actions)
	assert any(action.action_kind.value == "merge" for action in actions)

	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=3, move_time_limit_ms=30000)
	decision = controller.choose_action(engine, actions)
	# Decision must be a legal action; any action type is now valid
	assert decision.action in actions
	assert decision.action.action_kind.value in ("regular", "split", "merge")


def test_simple_minimax_uses_expected_value_for_low_probability_capture() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
	_add_piece(
		board,
		PieceType.ROOK,
		Color.WHITE,
		"a1",
		piece_id="wr",
		branches={
			Position.from_algebraic("a1"): 0.4,
			Position.from_algebraic("h1"): 0.6,
		},
	)

	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=19, move_time_limit_ms=30000)
	decision = controller.choose_action(engine, actions)

	assert decision.action.piece_id == "wr"
	assert decision.action.source == Position.from_algebraic("a1")
	assert decision.action.target == Position.from_algebraic("a8")
	assert decision.action.is_capture is True


def test_simple_minimax_decision_debug_has_required_fields() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=31, move_time_limit_ms=500)

	decision = controller.choose_action(engine, actions)
	debug = decision.diagnostics.get("decision_debug")

	assert isinstance(debug, dict)
	assert debug.get("selected_action") == decision.action.short_label()
	assert "action_type" in debug
	assert "score" in debug
	assert "pre_minimax_score" in debug
	assert "worst_reply_score" in debug
	assert "used_fallback" in debug
	assert "timeout_triggered" in debug
	assert isinstance(debug.get("top_reasons"), list)


def test_simple_minimax_timeout_fallback_prioritizes_capture() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr")
	_add_piece(board, PieceType.PAWN, Color.BLACK, "a7", piece_id="bp")
	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=23, move_time_limit_ms=500)

	decision = controller.choose_action(
		engine,
		actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	debug = decision.diagnostics.get("decision_debug")

	assert decision.action.is_capture is True
	assert decision.diagnostics.get("used_fallback") is True
	assert decision.diagnostics.get("timeout_triggered") is True
	assert isinstance(debug, dict)
	assert debug.get("used_fallback") is True
	assert debug.get("timeout_triggered") is True
	assert any("fallback used due to timeout" in reason for reason in debug.get("top_reasons", []))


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
	assert decision.diagnostics.get("hybridized_mcts") is not True
	assert decision.diagnostics.get("heuristic_primary") is None

def test_hybrid_v1_prefers_promotion() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp")
	engine = QuantumChessEngine(board)
	controller = build_controller("hybrid_v1", Color.WHITE, seed=5, move_time_limit_ms=320)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")
	assert decision.diagnostics.get("hybrid") is True


def test_bot_type_error_surfaces_after_one_call() -> None:
	calls = []

	class RaisingController:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Raising Bot"})()

		def choose_action(self, engine, legal_actions, *, deadline_at_monotonic=None):
			calls.append(deadline_at_monotonic)
			raise TypeError("bot bug")

	runner = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=13)
	)
	runner.white_controller = RaisingController()

	try:
		runner.step()
	except TypeError as error:
		assert str(error) == "bot bug"
	else:
		raise AssertionError("TypeError from the bot was swallowed")
	assert len(calls) == 1


def test_bot_with_keyword_arguments_receives_deadline() -> None:
	received = {}

	class KwargsController:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Kwargs Bot"})()

		def choose_action(self, engine, legal_actions, **kwargs):
			received.update(kwargs)
			return BotDecision(legal_actions[0], None, len(legal_actions), 0.0)

	runner = SimulationRunner(
		MatchConfig(
			white_controller_key="random_v1",
			black_controller_key="random_v1",
			seed=13,
			move_time_limit_ms=250,
		)
	)
	runner.white_controller = KwargsController()
	runner.step()

	assert received["deadline_at_monotonic"] is not None


def _human_runner(board: QuantumBoard) -> SimulationRunner:
	return SimulationRunner(MatchConfig(seed=5), engine=QuantumChessEngine(board))


def _play(runner: SimulationRunner, piece_id: str, square: str) -> None:
	target = Position.from_algebraic(square)
	action = next(
		action
		for action in runner.available_actions()
		if action.piece_id == piece_id and action.action_kind.value == "regular" and action.target == target
	)
	runner.apply_action(action)


def test_white_win_on_ply_five_counts_three_full_moves() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a8", piece_id="wr", has_moved=True)
	runner = _human_runner(board)

	_play(runner, "wk", "e2")
	assert runner.build_result("in_progress").full_moves == 1
	_play(runner, "bk", "f7")
	_play(runner, "wk", "e1")
	_play(runner, "bk", "e8")
	_play(runner, "wr", "e8")

	assert runner.result is not None
	assert runner.result.winner == Color.WHITE
	assert runner.result.total_plies == 5
	assert runner.result.full_moves == 3


def test_illegal_human_move_returns_a_message() -> None:
	runner = SimulationRunner(MatchConfig(seed=5))
	legal = runner.available_actions()[0]
	illegal = BotAction(
		action_kind=legal.action_kind,
		piece_id="missing_piece",
		source=legal.source,
		target=legal.target,
	)

	outcome = runner.apply_action(illegal)

	assert outcome.success is False
	assert outcome.message
	assert runner.action_records == []
	assert not runner.match_finished


def test_seed_outside_signed_64_bit_is_rejected_before_the_match() -> None:
	for seed in (99999999999999999999, 2**63, -(2**63) - 1):
		try:
			SimulationRunner(MatchConfig(seed=seed))
		except ValueError as error:
			assert "seed must be between" in str(error)
		else:
			raise AssertionError(f"seed {seed} was accepted")


def test_cli_rejects_out_of_range_seed_with_exit_code_2() -> None:
	for command in ("botmatch", "simulate"):
		for seed in ("99999999999999999999", str(-(2**63) - 1)):
			stderr = io.StringIO()
			try:
				with contextlib.redirect_stderr(stderr):
					_build_parser().parse_args([command, "--seed", seed])
			except SystemExit as error:
				assert error.code == 2
				assert "seed must be between" in stderr.getvalue()
			else:
				raise AssertionError(f"{command} accepted seed {seed}")
		assert _build_parser().parse_args([command, "--seed", str(2**63 - 1)]).seed == 2**63 - 1


def test_boundary_seeds_are_saved() -> None:
	with TemporaryDirectory() as temp_dir:
		db = GameDatabase(Path(temp_dir) / "seeds.db")
		for seed in (-(2**63), 2**63 - 1):
			result = SimulationRunner(
				MatchConfig(
					white_controller_key="random_v1",
					black_controller_key="random_v1",
					seed=seed,
					max_full_moves=1,
				)
			).run()
			assert db.get_quantum_match_by_id(db.record_quantum_match(result))["seed"] == seed


def test_setup_screen_seed_box_stops_at_18_digits() -> None:
	os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
	os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
	import pygame

	from frontend.pygame_app import AppSettings, GameSetupScreen

	pygame.init()
	setup = GameSetupScreen(pygame.display.set_mode((1280, 720)), AppSettings())
	setup.seed_mode = "manual"
	setup.seed_input_active = True
	setup.handle_events(
		[pygame.event.Event(pygame.KEYDOWN, key=pygame.K_9, unicode="9") for _ in range(20)]
	)

	assert setup.seed_text == "9" * 18
	assert setup._build_match_config().seed == int("9" * 18)


def run_all_tests():
	"""Run the AI simulation tests."""
	test_enumerator_includes_castling_split_castling_and_merge()
	test_enumerator_includes_pass_through_en_passant_and_promotion_actions()
	test_simulation_runner_is_seed_reproducible()
	test_simulation_runner_detects_no_legal_actions()
	test_illegal_bot_actions_are_converted_into_losses()
	test_heuristic_bot_prefers_promotion()
	test_automated_controller_catalog_exposes_public_bots()
	test_heuristic_v2_prefers_promotion()
	test_heuristic_v2_matches_strict_maximin()
	test_simple_minimax_prefers_promotion()
	test_simple_minimax_considers_all_action_types()
	test_simple_minimax_uses_expected_value_for_low_probability_capture()
	test_simple_minimax_decision_debug_has_required_fields()
	test_simple_minimax_timeout_fallback_prioritizes_capture()
	test_mcts_v1_prefers_promotion()
	test_hybrid_v1_prefers_promotion()
	test_bot_type_error_surfaces_after_one_call()
	test_bot_with_keyword_arguments_receives_deadline()
	test_white_win_on_ply_five_counts_three_full_moves()
	test_illegal_human_move_returns_a_message()
	test_seed_outside_signed_64_bit_is_rejected_before_the_match()
	test_cli_rejects_out_of_range_seed_with_exit_code_2()
	test_boundary_seeds_are_saved()
	test_setup_screen_seed_box_stops_at_18_digits()
	return True


if __name__ == "__main__":
	run_all_tests()
