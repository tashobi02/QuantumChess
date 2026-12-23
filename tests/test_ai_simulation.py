"""Tests for the quantum AI action enumeration and simulation runner."""

import contextlib
import copy
import io
import os
import sys
import threading
import time
import unittest.mock
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import (
	CONTROLLER_CATALOG,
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
from backend.quantum.entanglement import EntanglementManager
from backend.replay_state import deserialize_quantum_board, serialize_quantum_board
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
	controller = build_controller("heuristic_v2", Color.WHITE, seed=5)
	actions = enumerate_legal_actions(engine)

	decision = controller.choose_action(engine, actions)
	assert decision.action.piece_id == "wp"
	assert decision.action.target == Position.from_algebraic("a8")


def test_automated_controller_catalog_exposes_public_bots() -> None:
	keys = automated_controller_keys()
	assert keys == ["heuristic_v2", "simple_minimax_v1"]


def test_removed_bots_are_gone_from_the_catalog() -> None:
	assert sorted(CONTROLLER_CATALOG) == ["heuristic_v2", "human", "random_v1", "simple_minimax_v1"]
	for key in ("heuristic_v1", "mcts_v1", "hybrid_v1"):
		try:
			build_controller(key, Color.WHITE)
		except KeyError:
			pass
		else:
			raise AssertionError(f"{key} can still be built")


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


def test_heuristic_v2_takes_free_king_at_250ms() -> None:
	classical_board = _empty_board()
	_add_piece(classical_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(classical_board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr")
	_add_piece(classical_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq")
	_add_piece(classical_board, PieceType.KNIGHT, Color.WHITE, "b1", piece_id="wn")
	_add_piece(classical_board, PieceType.PAWN, Color.WHITE, "e2", piece_id="wpe")
	_add_piece(classical_board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
	_add_piece(classical_board, PieceType.QUEEN, Color.BLACK, "d4", piece_id="bq")

	classical_engine = QuantumChessEngine(classical_board)
	classical_actions = enumerate_legal_actions(classical_engine)
	classical_bot = build_controller("heuristic_v2", Color.WHITE, seed=7, move_time_limit_ms=250)
	classical_decision = classical_bot.choose_action(classical_engine, classical_actions)
	assert classical_decision.action.piece_id == "wr"
	assert classical_decision.action.target == Position.from_algebraic("a8")
	assert classical_decision.action.is_capture is True

	quantum_board = _empty_board()
	_add_piece(quantum_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
	_add_piece(quantum_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq")
	_add_piece(
		quantum_board,
		PieceType.ROOK,
		Color.WHITE,
		"a1",
		piece_id="wr",
		branches={
			Position.from_algebraic("a1"): 0.25,
			Position.from_algebraic("h1"): 0.75,
		},
	)
	_add_piece(quantum_board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
	_add_piece(quantum_board, PieceType.KNIGHT, Color.BLACK, "d4", piece_id="bn")

	quantum_engine = QuantumChessEngine(quantum_board)
	quantum_actions = enumerate_legal_actions(quantum_engine)
	for seed in range(10):
		bot = build_controller("heuristic_v2", Color.WHITE, seed=seed, move_time_limit_ms=250)
		decision = bot.choose_action(quantum_engine, quantum_actions)
		assert decision.action.piece_id == "wr"
		assert decision.action.source == Position.from_algebraic("a1")
		assert decision.action.target == Position.from_algebraic("a8")
		assert decision.action.is_capture is True


def test_heuristic_v2_never_reports_partly_searched_move_as_scored() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "a1", piece_id="wk")
	_add_piece(board, PieceType.PAWN, Color.WHITE, "c2", piece_id="wp")
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk")
	_add_piece(board, PieceType.PAWN, Color.BLACK, "f7", piece_id="bp")
	engine = QuantumChessEngine(board)
	actions = enumerate_legal_actions(engine)
	replies_per_root = len(enumerate_legal_actions(engine, color=Color.BLACK))
	assert replies_per_root == 9

	original_clone = QuantumChessEngine.clone_for_simulation
	saw_incomplete_zero = False
	saw_incomplete_partial = False

	for cutoff in range(0, 30):
		state = {"clones": 0}

		def fake_perf_counter() -> float:
			return 10.0 if state["clones"] >= cutoff else 0.0

		def counting_clone(self_engine, sampler):
			cloned = original_clone(self_engine, sampler)
			state["clones"] += 1
			return cloned

		bot = build_controller("heuristic_v2", Color.WHITE, seed=5, move_time_limit_ms=250)
		with (
			unittest.mock.patch("time.perf_counter", side_effect=fake_perf_counter),
			unittest.mock.patch.object(QuantumChessEngine, "clone_for_simulation", counting_clone),
		):
			decision = bot.choose_action(engine, actions, deadline_at_monotonic=1.0)

		assert decision.action in actions
		root_scored = decision.diagnostics.get("root_scored", 0)
		replies_evaluated = decision.diagnostics.get("replies_evaluated", 0)
		incomplete = decision.diagnostics.get("incomplete_reply_sets", 0)

		assert root_scored <= replies_evaluated // replies_per_root
		if root_scored == 0:
			assert decision.chosen_score is None
		else:
			assert decision.chosen_score is not None

		if incomplete > 0 and root_scored == 0:
			saw_incomplete_zero = True
		if incomplete > 0 and root_scored >= 1:
			saw_incomplete_partial = True

	assert saw_incomplete_zero
	assert saw_incomplete_partial

	# Deadline expiring inside reply enumeration truncates replies and must not count as scored.
	enum_state = {"clones": 0, "post_static_checks": 0}

	def enum_fake_perf_counter() -> float:
		if enum_state["clones"] >= len(actions):
			enum_state["post_static_checks"] += 1
			if enum_state["post_static_checks"] >= 4:
				return 10.0
		return 0.0

	def enum_counting_clone(self_engine, sampler):
		cloned = original_clone(self_engine, sampler)
		enum_state["clones"] += 1
		return cloned

	trunc_bot = build_controller("heuristic_v2", Color.WHITE, seed=5, move_time_limit_ms=250)
	with (
		unittest.mock.patch("time.perf_counter", side_effect=enum_fake_perf_counter),
		unittest.mock.patch.object(QuantumChessEngine, "clone_for_simulation", enum_counting_clone),
	):
		trunc_decision = trunc_bot.choose_action(engine, actions, deadline_at_monotonic=1.0)

	assert trunc_decision.action in actions
	assert trunc_decision.diagnostics.get("root_scored") == 0
	assert trunc_decision.diagnostics.get("incomplete_reply_sets", 0) >= 1
	assert trunc_decision.chosen_score is None
	assert trunc_decision.diagnostics.get("deadline_hit") is True


def test_heuristic_v2_returns_legal_move_with_1ms_limit() -> None:
	start_engine = QuantumChessEngine(seed=3)
	start_actions = enumerate_legal_actions(start_engine)

	bot = build_controller("heuristic_v2", Color.WHITE, seed=3, move_time_limit_ms=1)
	decision = bot.choose_action(start_engine, start_actions)
	assert decision.action in start_actions
	if decision.diagnostics.get("root_scored", 0) == 0:
		assert decision.chosen_score is None
	else:
		assert decision.chosen_score is not None
		assert decision.diagnostics.get("replies_evaluated", 0) > 0

	expired_bot = build_controller("heuristic_v2", Color.WHITE, seed=3, move_time_limit_ms=250)
	expired = expired_bot.choose_action(
		start_engine,
		start_actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert expired.action in start_actions
	assert expired.diagnostics.get("timeout_fallback") is True
	assert expired.diagnostics.get("root_scored") == 0
	assert expired.chosen_score is None

	midgame = QuantumChessEngine(seed=3)
	for label in (
		"regular:e2->e4",
		"regular:e7->e5",
		"split:g1->f3|h3",
		"split:g8->f6|h6",
		"regular:f1->c4",
		"split:b8->a6|c6",
	):
		step_actions = enumerate_legal_actions(midgame)
		match = next(action for action in step_actions if action.short_label() == label)
		assert apply_action(midgame, match).success

	midgame_actions = enumerate_legal_actions(midgame)
	midgame_bot = build_controller("heuristic_v2", midgame.board.turn, seed=5, move_time_limit_ms=1)
	midgame_decision = midgame_bot.choose_action(midgame, midgame_actions)
	assert midgame_decision.action in midgame_actions


def test_heuristic_v2_version_outcomes_and_anti_repetition() -> None:
	from backend.ai import outcomes, simple_minimax

	assert CONTROLLER_CATALOG["heuristic_v2"].version == "v3"
	assert simple_minimax._BranchNeeded is outcomes._BranchNeeded
	assert simple_minimax._PrefixOutcomeSampler is outcomes._PrefixOutcomeSampler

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
	capture = next(
		action
		for action in enumerate_legal_actions(engine)
		if action.piece_id == "wr" and action.target == Position.from_algebraic("a8")
	)
	branches = outcomes.exact_action_outcomes(engine, capture)
	assert branches is not None
	assert len(branches) == 2
	assert abs(sum(prob for prob, _ in branches) - 1.0) <= 1e-9
	winning_prob = sum(prob for prob, state in branches if state.board.winner == Color.WHITE)
	assert abs(winning_prob - 0.4) <= 1e-9

	rep_board = _empty_board()
	_add_piece(rep_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(rep_board, PieceType.ROOK, Color.WHITE, "b1", piece_id="wr", has_moved=True)
	_add_piece(rep_board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	rep_engine = QuantumChessEngine(rep_board)
	rep_actions = enumerate_legal_actions(rep_engine)
	rep_bot = build_controller("heuristic_v2", Color.WHITE, seed=7, move_time_limit_ms=250)
	rep_bot._last_action = next(
		action
		for action in rep_actions
		if action.piece_id == "wr" and action.target == Position.from_algebraic("a1")
	)
	# Swap source/target to represent the previous move a1->b1 so b1->a1 is its exact reversal.
	reversal = rep_bot._last_action
	rep_bot._last_action = BotAction(
		action_kind=reversal.action_kind,
		piece_id="wr",
		source=Position.from_algebraic("a1"),
		target=Position.from_algebraic("b1"),
	)
	rep_decision = rep_bot.choose_action(rep_engine, rep_actions)
	assert rep_decision.action != reversal


def _exact_king_loss_risk(engine: QuantumChessEngine, action: BotAction) -> float:
	from backend.ai.outcomes import exact_action_outcomes

	mover = engine.board.turn
	opponent = opponent_color(mover)
	risk = 0.0
	outcomes = exact_action_outcomes(engine, action)
	assert outcomes is not None
	for prob, state in outcomes:
		if state.board.winner is not None:
			if state.board.winner == opponent:
				risk += prob
			continue
		king_squares = {
			sq
			for piece in state.board.pieces.values()
			if piece.color == mover and piece.piece_type == PieceType.KING
			for sq in piece.branches
		}
		worst = 0.0
		for reply in enumerate_legal_actions(state, color=opponent):
			if not reply.is_capture or reply.target not in king_squares:
				continue
			reply_outcomes = exact_action_outcomes(state, reply)
			assert reply_outcomes is not None
			loss_prob = sum(rp for rp, end_state in reply_outcomes if end_state.board.winner == opponent)
			if loss_prob > worst:
				worst = loss_prob
		risk += prob * worst
	return risk


def _max_opponent_promotion_probability(engine: QuantumChessEngine, action: BotAction) -> float:
	from backend.ai.outcomes import exact_action_outcomes

	mover = engine.board.turn
	opponent = opponent_color(mover)
	promo_row = 0 if opponent == Color.WHITE else 7
	total = 0.0
	outcomes = exact_action_outcomes(engine, action)
	assert outcomes is not None
	for prob, state in outcomes:
		if state.board.winner is not None:
			continue
		pawn_ids = {
			piece.piece_id
			for piece in state.board.pieces.values()
			if piece.color == opponent and piece.piece_type == PieceType.PAWN
		}
		if not pawn_ids:
			continue
		queens_before = sum(
			1
			for piece in state.board.pieces.values()
			if piece.color == opponent and piece.piece_type == PieceType.QUEEN
		)
		worst = 0.0
		for reply in enumerate_legal_actions(state, color=opponent):
			if reply.piece_id not in pawn_ids or reply.target.row != promo_row:
				continue
			reply_outcomes = exact_action_outcomes(state, reply)
			assert reply_outcomes is not None
			promo_prob = sum(
				rp
				for rp, end_state in reply_outcomes
				if sum(
					1
					for piece in end_state.board.pieces.values()
					if piece.color == opponent and piece.piece_type == PieceType.QUEEN
				)
				> queens_before
			)
			if promo_prob > worst:
				worst = promo_prob
		total += prob * worst
	return total


def test_heuristic_v2_step1_king_risk_saves_attacked_king() -> None:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "g1", piece_id="wk", has_moved=True)
	for sq in ("f2", "g2", "h2", "c4", "d3"):
		_add_piece(board, PieceType.PAWN, Color.WHITE, sq, piece_id=f"wp_{sq}", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "c3", piece_id="wn_c3", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "f3", piece_id="wn_f3", has_moved=True)
	_add_piece(board, PieceType.BISHOP, Color.WHITE, "b5", piece_id="wb_b5", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br_a1", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "h7", piece_id="bp_h7", has_moved=True)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=250)
	decision = bot.choose_action(engine, actions)

	assert decision.action in actions
	assert _exact_king_loss_risk(engine, decision.action) == 0.0
	assert decision.chosen_score is None or decision.chosen_score > -1000.0

	# Verify quantum blocker geometry risk directly: one piece spanning multiple path
	# squares uses (1 - sum(q)), and distinct blocking pieces multiply.
	qboard = _empty_board(turn=Color.BLACK)
	_add_piece(
		qboard,
		PieceType.KING,
		Color.WHITE,
		"g1",
		piece_id="wk",
		has_moved=True,
		branches={Position.from_algebraic("g1"): 0.5, Position.from_algebraic("h2"): 0.5},
	)
	_add_piece(
		qboard,
		PieceType.ROOK,
		Color.BLACK,
		"a1",
		piece_id="br",
		has_moved=True,
		branches={Position.from_algebraic("a1"): 0.5, Position.from_algebraic("b1"): 0.5},
	)
	_add_piece(
		qboard,
		PieceType.KNIGHT,
		Color.WHITE,
		"c1",
		piece_id="wn",
		has_moved=True,
		branches={
			Position.from_algebraic("c1"): 0.25,
			Position.from_algebraic("d1"): 0.5,
			Position.from_algebraic("c3"): 0.25,
		},
	)
	_add_piece(
		qboard,
		PieceType.BISHOP,
		Color.WHITE,
		"e1",
		piece_id="wb",
		has_moved=True,
		branches={Position.from_algebraic("e1"): 0.5, Position.from_algebraic("e5"): 0.5},
	)
	_add_piece(qboard, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	# From a1 (0.5): b1 is br's own branch (does not block); wn blocks c1+d1 (1-0.75=0.25);
	# wb blocks e1 (1-0.5=0.5) -> 0.5 * 0.5 * 0.25 * 0.5 = 0.03125.
	# From b1 (0.5): same wn and wb blockers -> 0.03125.
	assert abs(bot._king_capture_risk(qboard, Color.BLACK) - 0.03125) <= 1e-9

	# When one blocking piece has 100% mass across two path squares, sliding path is fully blocked.
	blocked_board = _empty_board(turn=Color.BLACK)
	_add_piece(blocked_board, PieceType.KING, Color.WHITE, "g1", piece_id="wk", has_moved=True)
	_add_piece(blocked_board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br", has_moved=True)
	_add_piece(
		blocked_board,
		PieceType.KNIGHT,
		Color.WHITE,
		"b1",
		piece_id="wn",
		has_moved=True,
		branches={Position.from_algebraic("b1"): 0.5, Position.from_algebraic("d1"): 0.5},
	)
	_add_piece(blocked_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert bot._king_capture_risk(blocked_board, Color.BLACK) == 0.0

	# Attacker's own branch on the path does not block: br@{a1: 0.75, b1: 0.25} attacks wk@g1 (1.0).
	# Hand check: from a1 (0.75), br's own b1 (0.25) collapses away upon observing br@a1, so
	# clear_prob = 1.0 and risk = 0.75 * 1.0 = 0.75 (from b1: 0.25 * 1.0 = 0.25; max = 0.75).
	# If br@b1 erroneously blocked a1->g1, risk would drop to 0.75 * (1 - 0.25) = 0.5625.
	attacker_self_board = _empty_board(turn=Color.BLACK)
	_add_piece(attacker_self_board, PieceType.KING, Color.WHITE, "g1", piece_id="wk", has_moved=True)
	_add_piece(
		attacker_self_board,
		PieceType.ROOK,
		Color.BLACK,
		"a1",
		piece_id="br",
		has_moved=True,
		branches={Position.from_algebraic("a1"): 0.75, Position.from_algebraic("b1"): 0.25},
	)
	_add_piece(attacker_self_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert abs(bot._king_capture_risk(attacker_self_board, Color.BLACK) - 0.75) <= 1e-9

	# King's own branch on the path does not block: br@a1 (1.0) attacks wk@{d1: 0.25, g1: 0.75}.
	# Hand check: towards g1 (0.75) through wk's own d1 (0.25), absent-observation normalization
	# cancels (1 - 0.25), giving 1.0 * 0.75 = 0.75 (towards d1: 0.25; max = 0.75).
	# If wk@d1 erroneously blocked a1->g1, risk would drop to 0.75 * (1 - 0.25) = 0.5625.
	king_self_board = _empty_board(turn=Color.BLACK)
	_add_piece(
		king_self_board,
		PieceType.KING,
		Color.WHITE,
		"d1",
		piece_id="wk",
		has_moved=True,
		branches={Position.from_algebraic("d1"): 0.25, Position.from_algebraic("g1"): 0.75},
	)
	_add_piece(king_self_board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br", has_moved=True)
	_add_piece(king_self_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert abs(bot._king_capture_risk(king_self_board, Color.BLACK) - 0.75) <= 1e-9

	# Pawn capture direction for both colours: one attacking and one non-attacking pawn each.
	black_bot = build_controller("heuristic_v2", Color.BLACK, seed=1, move_time_limit_ms=250)

	bp_attacks_wk = _empty_board(turn=Color.BLACK)
	_add_piece(bp_attacks_wk, PieceType.KING, Color.WHITE, "e4", piece_id="wk", has_moved=True)
	_add_piece(bp_attacks_wk, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp", has_moved=True)
	_add_piece(bp_attacks_wk, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert abs(bot._king_capture_risk(bp_attacks_wk, Color.BLACK) - 1.0) <= 1e-9

	bp_misses_wk = _empty_board(turn=Color.BLACK)
	_add_piece(bp_misses_wk, PieceType.KING, Color.WHITE, "e4", piece_id="wk", has_moved=True)
	_add_piece(bp_misses_wk, PieceType.PAWN, Color.BLACK, "d3", piece_id="bp", has_moved=True)
	_add_piece(bp_misses_wk, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert bot._king_capture_risk(bp_misses_wk, Color.BLACK) == 0.0

	wp_attacks_bk = _empty_board(turn=Color.WHITE)
	_add_piece(wp_attacks_bk, PieceType.KING, Color.BLACK, "e5", piece_id="bk", has_moved=True)
	_add_piece(wp_attacks_bk, PieceType.PAWN, Color.WHITE, "d4", piece_id="wp", has_moved=True)
	_add_piece(wp_attacks_bk, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
	assert abs(black_bot._king_capture_risk(wp_attacks_bk, Color.WHITE) - 1.0) <= 1e-9

	wp_misses_bk = _empty_board(turn=Color.WHITE)
	_add_piece(wp_misses_bk, PieceType.KING, Color.BLACK, "e5", piece_id="bk", has_moved=True)
	_add_piece(wp_misses_bk, PieceType.PAWN, Color.WHITE, "d6", piece_id="wp", has_moved=True)
	_add_piece(wp_misses_bk, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
	assert black_bot._king_capture_risk(wp_misses_bk, Color.WHITE) == 0.0


def test_heuristic_v2_timed_replies_prioritize_opponent_promotion() -> None:
	# Position 2 from review: quiet promotion b2->b1 must not be hidden by the 10-reply cap.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h3", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "f1", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a5", piece_id="wp", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "b2", piece_id="bp", has_moved=True)
	_add_piece(board, PieceType.BISHOP, Color.BLACK, "e5", piece_id="bb", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "g6", piece_id="br", has_moved=True)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)

	# _reply_priority itself stays unchanged so no-limit mode ordering is preserved.
	probe_black = engine.clone_for_simulation(RandomBernoulliSampler(seed=1))
	probe_black.board.turn = Color.BLACK
	promo_reply = next(
		a
		for a in enumerate_legal_actions(probe_black, color=Color.BLACK)
		if a.piece_id == "bp" and a.target == Position.from_algebraic("b1")
	)
	assert bot._reply_priority(probe_black, promo_reply, Color.BLACK) == 0.0

	decision = bot.choose_action(engine, actions)
	assert decision.chosen_score is not None
	assert decision.chosen_score > -40.0
	assert _max_opponent_promotion_probability(engine, decision.action) < 1.0 - 1e-9

	# Position where blocking the opponent's promotion is in the top 12 roots:
	# Na3->b1 stops b2->b1=Q, whereas Na3->c4 only looks better if b2->b1 is cut at 10 replies.
	block_board = _empty_board()
	_add_piece(block_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(block_board, PieceType.KNIGHT, Color.WHITE, "a3", piece_id="wn", has_moved=True)
	_add_piece(block_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(block_board, PieceType.PAWN, Color.BLACK, "b2", piece_id="bp", has_moved=True)
	_add_piece(block_board, PieceType.BISHOP, Color.BLACK, "e5", piece_id="bb", has_moved=True)
	_add_piece(block_board, PieceType.ROOK, Color.BLACK, "g6", piece_id="br", has_moved=True)

	block_engine = QuantumChessEngine(block_board, seed=1)
	block_actions = enumerate_legal_actions(block_engine)
	block_bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	block_decision = block_bot.choose_action(block_engine, block_actions)
	assert block_decision.action.piece_id == "wn"
	assert block_decision.action.target == Position.from_algebraic("b1")


def test_heuristic_v2_step1_promotion_by_capture_avoids_ranked_outside_top_12() -> None:
	from backend.ai.outcomes import exact_action_outcomes

	# White Bb1 blocks straight push b2->b1, so Black's only promotion is by capture (b2xc1=Q).
	# White Pc2 traps Rc1 on rank 1 (zero center gain), while Ra4 has >12 center moves/splits,
	# pushing every Rc1 escape move well outside the old top 12 (rank 63 under _fast_static_score).
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.BISHOP, Color.WHITE, "b1", piece_id="wb_b1", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "c1", piece_id="wr_c1", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "c2", piece_id="wp_c2", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a4", piece_id="wr_a4", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "b2", piece_id="bp", has_moved=True)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)

	# Confirm that under the old score (without promotion threat), every escape falls outside top 12.
	old_ranked = []
	for action in actions:
		outcomes = exact_action_outcomes(engine, action)
		assert outcomes is not None
		old_s1 = sum(p * bot._fast_static_score(oe, Color.BLACK) for p, oe in outcomes)
		old_ranked.append((old_s1, action))
	old_ranked.sort(key=lambda item: (-round(item[0], 9), item[1].short_label()))
	first_escape_rank = next(
		idx for idx, (_, action) in enumerate(old_ranked, 1) if action.piece_id == "wr_c1"
	)
	assert first_escape_rank > bot.max_root_candidates

	decision = bot.choose_action(engine, actions)
	assert decision.action.piece_id == "wr_c1"
	assert decision.chosen_score is not None
	assert decision.chosen_score > 100.0
	assert _max_opponent_promotion_probability(engine, decision.action) == 0.0


def test_heuristic_v2_step1_promotion_threat_geometry() -> None:
	from backend.ai.evaluation import expected_material
	from backend.ai.outcomes import exact_action_outcomes

	white_bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=250)
	black_bot = build_controller("heuristic_v2", Color.BLACK, seed=1, move_time_limit_ms=250)

	# 1) Split pawn pushing straight to empty b1: engine promotes the whole piece without
	#    observing the branch, yielding a deterministic 1.0 * 10 * (9 - 1) = 80.0 loss.
	split_straight = _empty_board(turn=Color.BLACK)
	_add_piece(split_straight, PieceType.KING, Color.WHITE, "h3", piece_id="wk", has_moved=True)
	_add_piece(split_straight, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(
		split_straight,
		PieceType.PAWN,
		Color.BLACK,
		"b2",
		piece_id="bp",
		has_moved=True,
		branches={Position.from_algebraic("b2"): 0.4, Position.from_algebraic("c4"): 0.6},
	)
	split_straight_engine = QuantumChessEngine(split_straight, seed=1)
	push_action = next(
		a
		for a in enumerate_legal_actions(split_straight_engine, color=Color.BLACK)
		if a.piece_id == "bp" and a.target == Position.from_algebraic("b1")
	)
	push_outcomes = exact_action_outcomes(split_straight_engine, push_action)
	assert push_outcomes is not None
	engine_push_loss = 10.0 * sum(
		prob
		* (
			(expected_material(st.board, Color.BLACK) - expected_material(split_straight, Color.BLACK))
			- (expected_material(st.board, Color.WHITE) - expected_material(split_straight, Color.WHITE))
		)
		for prob, st in push_outcomes
	)
	assert abs(engine_push_loss - 80.0) <= 1e-9
	assert abs(white_bot._promotion_threat(split_straight, Color.BLACK) - 80.0) <= 1e-9
	assert (
		abs(
			white_bot._step1_static_score(split_straight_engine, Color.BLACK)
			- (white_bot._fast_static_score(split_straight_engine, Color.BLACK) - 80.0)
		)
		<= 1e-9
	)

	# 2) Split pawn capturing a split White rook diagonally while b1 is blocked:
	#    0.4 * 0.5 * 10 * (9 - 1 + 5) = 26.0, matching exact engine outcomes.
	split_capture = _empty_board(turn=Color.BLACK)
	_add_piece(split_capture, PieceType.KING, Color.WHITE, "h3", piece_id="wk", has_moved=True)
	_add_piece(
		split_capture,
		PieceType.ROOK,
		Color.WHITE,
		"a1",
		piece_id="wr",
		has_moved=True,
		branches={Position.from_algebraic("a1"): 0.5, Position.from_algebraic("h1"): 0.5},
	)
	_add_piece(split_capture, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(split_capture, PieceType.KNIGHT, Color.BLACK, "b1", piece_id="bn", has_moved=True)
	_add_piece(
		split_capture,
		PieceType.PAWN,
		Color.BLACK,
		"b2",
		piece_id="bp",
		has_moved=True,
		branches={Position.from_algebraic("b2"): 0.4, Position.from_algebraic("c4"): 0.6},
	)
	split_capture_engine = QuantumChessEngine(split_capture, seed=1)
	cap_action = next(
		a
		for a in enumerate_legal_actions(split_capture_engine, color=Color.BLACK)
		if a.piece_id == "bp" and a.target == Position.from_algebraic("a1")
	)
	cap_outcomes = exact_action_outcomes(split_capture_engine, cap_action)
	assert cap_outcomes is not None
	engine_cap_loss = 10.0 * sum(
		prob
		* (
			(expected_material(st.board, Color.BLACK) - expected_material(split_capture, Color.BLACK))
			- (expected_material(st.board, Color.WHITE) - expected_material(split_capture, Color.WHITE))
		)
		for prob, st in cap_outcomes
	)
	assert abs(engine_cap_loss - 26.0) <= 1e-9
	assert abs(white_bot._promotion_threat(split_capture, Color.BLACK) - 26.0) <= 1e-9
	assert (
		abs(
			white_bot._step1_static_score(split_capture_engine, Color.BLACK)
			- (white_bot._fast_static_score(split_capture_engine, Color.BLACK) - 26.0)
		)
		<= 1e-9
	)

	# 3) Partly occupied target square blocks straight pawn forward push completely in this engine.
	partly_occ = _empty_board(turn=Color.BLACK)
	_add_piece(partly_occ, PieceType.KING, Color.WHITE, "h3", piece_id="wk", has_moved=True)
	_add_piece(
		partly_occ,
		PieceType.ROOK,
		Color.WHITE,
		"b1",
		piece_id="wr",
		has_moved=True,
		branches={Position.from_algebraic("b1"): 0.5, Position.from_algebraic("f3"): 0.5},
	)
	_add_piece(partly_occ, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(partly_occ, PieceType.PAWN, Color.BLACK, "b2", piece_id="bp", has_moved=True)
	partly_occ_engine = QuantumChessEngine(partly_occ, seed=1)
	assert not any(
		a.piece_id == "bp" and a.target == Position.from_algebraic("b1")
		for a in enumerate_legal_actions(partly_occ_engine, color=Color.BLACK)
	)
	assert white_bot._promotion_threat(partly_occ, Color.BLACK) == 0.0
	assert (
		abs(
			white_bot._step1_static_score(partly_occ_engine, Color.BLACK)
			- white_bot._fast_static_score(partly_occ_engine, Color.BLACK)
		)
		<= 1e-9
	)

	# 4) Our king on the diagonal is excluded here (already priced by _king_capture_risk).
	king_diag = _empty_board(turn=Color.BLACK)
	_add_piece(king_diag, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
	_add_piece(king_diag, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(king_diag, PieceType.KNIGHT, Color.BLACK, "b1", piece_id="bn", has_moved=True)
	_add_piece(king_diag, PieceType.PAWN, Color.BLACK, "b2", piece_id="bp", has_moved=True)
	assert white_bot._promotion_threat(king_diag, Color.BLACK) == 0.0
	assert abs(white_bot._king_capture_risk(king_diag, Color.BLACK) - 1.0) <= 1e-9

	# 5) Both colours: White pawn on rank 7 (row 1) threatening Black, plus wrong-rank pawns give 0.
	white_promo = _empty_board(turn=Color.WHITE)
	_add_piece(white_promo, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(white_promo, PieceType.PAWN, Color.WHITE, "b7", piece_id="wp", has_moved=True)
	_add_piece(white_promo, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert abs(black_bot._promotion_threat(white_promo, Color.WHITE) - 80.0) <= 1e-9
	_add_piece(white_promo, PieceType.ROOK, Color.BLACK, "c8", piece_id="br", has_moved=True)
	assert abs(black_bot._promotion_threat(white_promo, Color.WHITE) - 130.0) <= 1e-9

	wrong_rank_white = _empty_board(turn=Color.WHITE)
	_add_piece(wrong_rank_white, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(wrong_rank_white, PieceType.PAWN, Color.WHITE, "b2", piece_id="wp", has_moved=True)
	_add_piece(wrong_rank_white, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert black_bot._promotion_threat(wrong_rank_white, Color.WHITE) == 0.0

	wrong_rank_black = _empty_board(turn=Color.BLACK)
	_add_piece(wrong_rank_black, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(wrong_rank_black, PieceType.PAWN, Color.BLACK, "b7", piece_id="bp", has_moved=True)
	_add_piece(wrong_rank_black, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	assert white_bot._promotion_threat(wrong_rank_black, Color.BLACK) == 0.0

	# 6) Decided boards skip promotion threat in _step1_static_score.
	decided = split_straight.copy()
	decided.winner = Color.WHITE
	decided_engine = QuantumChessEngine(decided, seed=1)
	assert white_bot._step1_static_score(decided_engine, Color.BLACK) == 100000.0


def test_heuristic_v2_timed_min_over_replies_decides_move() -> None:
	# Rb4xb7 wins a pawn immediately (best step-1 score = 0.0), but Black's best reply Ra7xb7
	# wins the rook (-50.0). Under min over replies, White must avoid b7 and play a safe center
	# move (-8.2); under max over replies, White would assume Black ignores the rook and pick b7.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "b4", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a7", piece_id="br", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "b7", piece_id="bp", has_moved=True)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	decision = bot.choose_action(engine, actions)

	assert decision.action in actions
	assert decision.action.target != Position.from_algebraic("b7")
	assert decision.action.is_capture is False
	assert decision.chosen_score is not None
	assert abs(decision.chosen_score - (-8.2)) <= 1e-6


def test_heuristic_v2_timed_outcome_probabilities_decide_move_and_score() -> None:
	# 1) Root outcome probabilities: Wr@{a2: 0.2, g3: 0.8}.
	#    g3xh3 (p=0.8, +10): 0.8*30 + 0.2*20 = 28.0 (uniform 0.5/0.5 gives 25.0).
	#    a2xa8 (p=0.2, +30): 0.2*50 + 0.8*20 = 26.0 (uniform 0.5/0.5 gives 35.0).
	root_board = _empty_board()
	_add_piece(root_board, PieceType.KING, Color.WHITE, "b1", piece_id="wk", has_moved=True)
	_add_piece(root_board, PieceType.PAWN, Color.WHITE, "h2", piece_id="wp", has_moved=True)
	_add_piece(
		root_board,
		PieceType.ROOK,
		Color.WHITE,
		"a2",
		piece_id="wr",
		has_moved=True,
		branches={Position.from_algebraic("a2"): 0.2, Position.from_algebraic("g3"): 0.8},
	)
	_add_piece(root_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(root_board, PieceType.KNIGHT, Color.BLACK, "a8", piece_id="bn", has_moved=True)
	_add_piece(root_board, PieceType.PAWN, Color.BLACK, "h3", piece_id="bp", has_moved=True)

	root_engine = QuantumChessEngine(root_board, seed=1)
	root_actions = enumerate_legal_actions(root_engine)
	root_bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	root_decision = root_bot.choose_action(root_engine, root_actions)

	assert root_decision.action.piece_id == "wr"
	assert root_decision.action.source == Position.from_algebraic("g3")
	assert root_decision.action.target == Position.from_algebraic("h3")
	assert root_decision.chosen_score is not None
	assert abs(root_decision.chosen_score - 28.0) <= 1e-6

	# 2) Reply outcome probabilities: Black Br@{a8: 0.2, g8: 0.8} defends Na6 with p=0.2.
	#    b6xa6 -> Black replies a8xa6 (p=0.2): 0.2*(-60) + 0.8*(-10) = -20.0 (uniform gives -35.0).
	#    b6xb5 -> Black has no recapture: -30.9 (or -30.0), beating -35.0 but losing to -20.0.
	reply_board = _empty_board()
	_add_piece(reply_board, PieceType.KING, Color.WHITE, "b1", piece_id="wk", has_moved=True)
	_add_piece(reply_board, PieceType.ROOK, Color.WHITE, "b6", piece_id="wr", has_moved=True)
	_add_piece(reply_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(reply_board, PieceType.KNIGHT, Color.BLACK, "a6", piece_id="bn", has_moved=True)
	_add_piece(reply_board, PieceType.PAWN, Color.BLACK, "b5", piece_id="bp", has_moved=True)
	_add_piece(
		reply_board,
		PieceType.ROOK,
		Color.BLACK,
		"a8",
		piece_id="br",
		has_moved=True,
		branches={Position.from_algebraic("a8"): 0.2, Position.from_algebraic("g8"): 0.8},
	)

	reply_engine = QuantumChessEngine(reply_board, seed=1)
	reply_actions = enumerate_legal_actions(reply_engine)
	reply_bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	reply_decision = reply_bot.choose_action(reply_engine, reply_actions)

	assert reply_decision.action.piece_id == "wr"
	assert reply_decision.action.source == Position.from_algebraic("b6")
	assert reply_decision.action.target == Position.from_algebraic("a6")
	assert reply_decision.chosen_score is not None
	assert abs(reply_decision.chosen_score - (-20.0)) <= 1e-6


def test_heuristic_v2_timed_falls_back_from_losing_root_on_timeout() -> None:
	# Position 4 from review: White Kg1, pawns f2 g2 h2, Nc1; Black Qd3, Ra1, Kh8, pawn h7.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "g1", piece_id="wk", has_moved=True)
	for sq in ("f2", "g2", "h2"):
		_add_piece(board, PieceType.PAWN, Color.WHITE, sq, piece_id=f"wp_{sq}", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "c1", piece_id="wn", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.BLACK, "d3", piece_id="bq", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "h7", piece_id="bp", has_moved=True)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)

	# 1) When root #0 finishes with a king-loss score and time runs out on root #1 while
	#    unsearched root #1 has a clearly better step-1 score, return root #1 with chosen_score=None.
	bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	seen_roots: list[int] = []

	def stub_losing_first_then_timeout(root_outcomes, opponent, reply_limit, search_deadline):
		seen_roots.append(len(seen_roots))
		if len(seen_roots) == 1:
			return (-100000.0, 4, True)
		return (0.0, 1, False)

	with unittest.mock.patch.object(bot, "_two_ply_expected_score", side_effect=stub_losing_first_then_timeout):
		decision = bot.choose_action(engine, actions)

	# Also compute which move was root #0 (ordinary non-king loss keeps today's behaviour).
	bot_ref = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	non_loss_calls = {"n": 0}

	def stub_ordinary_loss_then_timeout(root_outcomes, opponent, reply_limit, search_deadline):
		non_loss_calls["n"] += 1
		if non_loss_calls["n"] == 1:
			return (-50.0, 4, True)
		return (0.0, 1, False)

	with unittest.mock.patch.object(bot_ref, "_two_ply_expected_score", side_effect=stub_ordinary_loss_then_timeout):
		ordinary_decision = bot_ref.choose_action(engine, actions)

	assert decision.action in actions
	assert decision.action != ordinary_decision.action
	assert decision.chosen_score is None
	assert decision.diagnostics["root_scored"] == 1
	assert decision.diagnostics["deadline_hit"] is True

	# 2) Ordinary non-king loss (-50.0) keeps today's behaviour (returns searched root #0 and score).
	assert ordinary_decision.chosen_score is not None
	assert abs(ordinary_decision.chosen_score - (-50.0)) <= 1e-6
	assert ordinary_decision.diagnostics["root_scored"] == 1
	assert ordinary_decision.diagnostics["deadline_hit"] is True

	# 3) If every unsearched candidate also has a king-loss step-1 score, keep searched root #0.
	doomed_board = _empty_board()
	_add_piece(doomed_board, PieceType.KING, Color.WHITE, "g1", piece_id="wk", has_moved=True)
	for sq in ("f2", "g2", "h2"):
		_add_piece(doomed_board, PieceType.PAWN, Color.WHITE, sq, piece_id=f"wp_{sq}", has_moved=True)
	_add_piece(doomed_board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br", has_moved=True)
	_add_piece(doomed_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	doomed_engine = QuantumChessEngine(doomed_board, seed=1)
	doomed_actions = enumerate_legal_actions(doomed_engine)
	doomed_bot = build_controller("heuristic_v2", Color.WHITE, seed=1, move_time_limit_ms=500)
	doomed_calls = {"n": 0}

	def stub_doomed_timeout(root_outcomes, opponent, reply_limit, search_deadline):
		doomed_calls["n"] += 1
		if doomed_calls["n"] == 1:
			return (-100000.0, 3, True)
		return (0.0, 1, False)

	with unittest.mock.patch.object(doomed_bot, "_two_ply_expected_score", side_effect=stub_doomed_timeout):
		doomed_decision = doomed_bot.choose_action(doomed_engine, doomed_actions)

	assert doomed_decision.chosen_score is not None
	assert abs(doomed_decision.chosen_score - (-100000.0)) <= 1e-6
	assert doomed_decision.diagnostics["root_scored"] == 1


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


def test_simple_minimax_branch_limits_preserve_splits_and_prune_stale_rules() -> None:
	from backend.ai.simple_minimax import MAX_TOTAL_BRANCHES, enforce_branch_limits
	from backend.quantum.models import EntanglementRule

	# From the 32-piece starting position, split:g1->f3|h3 must stay 0.5/0.5 in lookahead.
	start_engine = QuantumChessEngine(seed=1)
	split_action = next(
		action
		for action in enumerate_legal_actions(start_engine)
		if action.short_label() == "split:g1->f3|h3"
	)
	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=500)
	outcomes = controller._simulate_outcomes(start_engine, split_action)
	assert len(outcomes) == 1
	prob, next_engine = outcomes[0]
	assert abs(prob - 1.0) <= 1e-9
	knight = next_engine.board.get_piece(split_action.piece_id)
	assert knight is not None
	assert set(knight.branches) == {
		Position.from_algebraic("f3"),
		Position.from_algebraic("h3"),
	}
	assert abs(knight.branches[Position.from_algebraic("f3")] - 0.5) <= 1e-9
	assert abs(knight.branches[Position.from_algebraic("h3")] - 0.5) <= 1e-9

	# Extra branches above MAX_TOTAL_BRANCHES (20) are pruned and stale entanglement rules dropped.
	board = _empty_board()
	squares = [Position(row, col) for row in range(8) for col in range(8)]
	for idx in range(MAX_TOTAL_BRANCHES + 1):
		sq_a = squares[2 * idx]
		sq_b = squares[2 * idx + 1]
		branches = {sq_a: 0.2, sq_b: 0.8} if idx == 0 else {sq_a: 0.5, sq_b: 0.5}
		board.add_piece(
			PieceType.ROOK,
			Color.WHITE if idx % 2 == 0 else Color.BLACK,
			sq_a,
			piece_id=f"p_{idx:02d}",
			branches=branches,
		)
	stale_rule = EntanglementRule(
		trigger_piece_id="p_00",
		trigger_square=squares[0],
		trigger_present=True,
		affected_piece_id="p_01",
		affected_square=squares[2],
		reason="stale-test",
	)
	valid_rule = EntanglementRule(
		trigger_piece_id="p_01",
		trigger_square=squares[2],
		trigger_present=True,
		affected_piece_id="p_02",
		affected_square=squares[4],
		reason="valid-test",
	)
	board.entanglement_rules = [stale_rule, valid_rule]
	engine = QuantumChessEngine(board)

	enforce_branch_limits(engine)

	extra_branches = sum(
		len(piece.branches) - 1
		for piece in engine.board.pieces.values()
		if not piece.is_eliminated()
	)
	assert extra_branches == MAX_TOTAL_BRANCHES
	assert engine.board.get_piece("p_00").branches == {squares[1]: 1.0}
	assert len(engine.board.get_piece("p_01").branches) == 2
	assert engine.board.entanglement_rules == [valid_rule]


def test_simple_minimax_takes_free_queen_instead_of_unscored_split() -> None:
	from backend.ai.simple_minimax import _select_candidate_actions

	# White is behind in material even after Rxd8, and has 0 pieces in superposition.
	# The old final quantum override treated unscored split:d1->e1|f1 as score 0.0,
	# overriding Rxd8 (-60.0) and throwing away a free queen.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.BISHOP, Color.WHITE, "g1", piece_id="wb", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f2", piece_id="wp_f2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g2", piece_id="wp_g2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "h2", piece_id="wp_h2", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "d1", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.BLACK, "d8", piece_id="bq", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a7", piece_id="br_a7", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "b7", piece_id="br_b7", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "c7", piece_id="br_c7", has_moved=True)
	board.move_number = 6  # past opening book and divisible by 3 (triggers FORCE & PERIODIC)

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	assert any(a.short_label() == "split:d1->e1|f1" for a in actions)

	controller = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=30000)
	decision = controller.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:d1xd8"
	assert decision.action.is_capture is True

	# One split is placed early in candidate selection so at least one split gets scored.
	candidates = _select_candidate_actions(engine, actions)
	first_split_index = next(
		idx for idx, a in enumerate(candidates) if a.action_kind.value == "split"
	)
	assert first_split_index <= 3


def test_simple_minimax_zero_score_fallback_uses_tactical_safety() -> None:
	# Timeout before any root is scored while White's king is attacked on e1:
	# fallback must run through _tactical_override to save the king rather than forcing a split.
	king_board = _empty_board()
	_add_piece(king_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(king_board, PieceType.ROOK, Color.WHITE, "h2", piece_id="wr", has_moved=True)
	_add_piece(king_board, PieceType.KING, Color.BLACK, "a8", piece_id="bk", has_moved=True)
	_add_piece(king_board, PieceType.ROOK, Color.BLACK, "e8", piece_id="br", has_moved=True)
	king_board.move_number = 6

	king_engine = QuantumChessEngine(king_board, seed=2)
	king_actions = enumerate_legal_actions(king_engine)
	king_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=2, move_time_limit_ms=500)
	king_decision = king_bot.choose_action(
		king_engine,
		king_actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert king_decision.diagnostics.get("used_fallback") is True
	assert king_decision.diagnostics.get("timeout_triggered") is True
	assert _exact_king_loss_risk(king_engine, king_decision.action) == 0.0

	# Timeout with a quiet position (move_number % 3 == 0, 0 quantum pieces) must not force a split.
	quiet_board = _empty_board()
	_add_piece(quiet_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(quiet_board, PieceType.KNIGHT, Color.WHITE, "b1", piece_id="wn", has_moved=True)
	_add_piece(quiet_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	quiet_board.move_number = 6
	quiet_engine = QuantumChessEngine(quiet_board, seed=2)
	quiet_actions = enumerate_legal_actions(quiet_engine)
	quiet_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=2, move_time_limit_ms=500)
	quiet_decision = quiet_bot.choose_action(
		quiet_engine,
		quiet_actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert quiet_decision.diagnostics.get("used_fallback") is True
	assert quiet_decision.diagnostics.get("timeout_triggered") is True
	assert quiet_decision.action.action_kind.value != "split"


def test_simple_minimax_zero_root_fallback_uses_static_scores() -> None:
	# 1) Promotion beats knight development when deadline expires before any root is scored.
	promo_board = _empty_board()
	_add_piece(promo_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(promo_board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp", has_moved=True)
	_add_piece(promo_board, PieceType.KNIGHT, Color.WHITE, "b1", piece_id="wn", has_moved=True)
	_add_piece(promo_board, PieceType.KING, Color.BLACK, "h5", piece_id="bk", has_moved=True)
	promo_board.move_number = 6

	promo_engine = QuantumChessEngine(promo_board, seed=1)
	promo_actions = enumerate_legal_actions(promo_engine)
	promo_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=250)
	promo_decision = promo_bot.choose_action(
		promo_engine,
		promo_actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert promo_decision.diagnostics.get("used_fallback") is True
	assert promo_decision.diagnostics.get("timeout_triggered") is True
	assert promo_decision.action.short_label() == "regular:a7->a8"
	promo_reasons = promo_decision.diagnostics["decision_debug"]["top_reasons"]
	assert any("fallback used due to timeout" in r for r in promo_reasons)
	assert all("selected first legal action" not in r for r in promo_reasons)

	# 2) Queen moves to defend own king (d1->b1) rather than stepping next to Black's king (d1->d4).
	queen_board = _empty_board()
	_add_piece(queen_board, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
	_add_piece(queen_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(queen_board, PieceType.KING, Color.BLACK, "e5", piece_id="bk", has_moved=True)
	queen_board.move_number = 6

	queen_engine = QuantumChessEngine(queen_board, seed=1)
	queen_actions = enumerate_legal_actions(queen_engine)
	queen_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=250)
	queen_decision = queen_bot.choose_action(
		queen_engine,
		queen_actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert queen_decision.diagnostics.get("used_fallback") is True
	assert queen_decision.diagnostics.get("timeout_triggered") is True
	assert queen_decision.action.short_label() == "regular:d1->b1"
	queen_reasons = queen_decision.diagnostics["decision_debug"]["top_reasons"]
	assert any("fallback used due to timeout" in r for r in queen_reasons)
	assert all("selected first legal action" not in r for r in queen_reasons)


def test_simple_minimax_final_split_override_does_not_restore_tactically_rejected_split() -> None:
	# Ra4 is attacked by Qc2 (net=-4.0 < 2.0, safe in _tactical_override, loses -50 in minimax).
	# Nh3 is attacked by Pg4 (net=2.0 >= 2.0, unsafe in _tactical_override) and can only flee to g1.
	# Minimax prefers split:h1->g1|h2 (+0.3 over h3->g1); _tactical_override rejects that split for
	# hanging Nh3 and replaces it with regular:h3->g1. The final split override must not restore it.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g2", piece_id="wpg2", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "h3", piece_id="wn", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f2", piece_id="wpf2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f4", piece_id="wpf4", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g5", piece_id="wpg5", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a4", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a3", piece_id="wpa3", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a5", piece_id="wpa5", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "b4", piece_id="wpb4", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.BLACK, "c2", piece_id="bq", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "g4", piece_id="bpg4", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:h3->g1"


def test_simple_minimax_final_split_override_preserves_capture() -> None:
	# Free capture of a 50% pawn scores 43.5 vs 40.3 for scored splits (gap 3.2 <= 5.0 <= 9.0).
	# King is safe, splits are scored, and no move was tactically rejected: only
	# `not best_action.is_capture` keeps the capture from being overridden by a split.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "d1", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(
		board,
		PieceType.PAWN,
		Color.BLACK,
		"d5",
		piece_id="bp",
		has_moved=True,
		branches={
			Position.from_algebraic("d5"): 0.5,
			Position.from_algebraic("h6"): 0.5,
		},
	)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:d1xd5"
	assert decision.action.is_capture is True


def test_simple_minimax_final_split_override_respects_king_in_danger() -> None:
	# Ra1 threatens Kh1 (_king_in_danger=True). Blocking with Re2->e1 is a non-capture
	# scoring 110.0; Qd2 has 3 double-blocking splits all scored at 101.605 (gap 8.395 <= 9.0).
	# Only `not _king_in_danger` stops the final split override from sacrificing the queen.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g2", piece_id="wpg2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "h2", piece_id="wph2", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "e2", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f2", piece_id="wpf2", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.WHITE, "d2", piece_id="wq", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "c2", piece_id="wpc2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "c3", piece_id="wpc3", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "d3", piece_id="wpd3", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "e3", piece_id="wpe3", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a1", piece_id="br", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:e2->e1"
	assert decision.action.is_capture is False


def test_simple_minimax_final_split_override_margin_blocks_piece_loss() -> None:
	# Ra8 attacks Na1; Pc2 blocks c2 so regular:a1->b3 is the only escape (non-capture, -10.0).
	# All 3 Kh1 splits are scored at -39.7 (gap 29.7: above 9.0, well below 50.0).
	# Only `_SPLIT_FORCE_MARGIN = 9.0` keeps the knight from being thrown away for a split.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "a1", piece_id="wn", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "c2", piece_id="wp", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "a8", piece_id="br", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:a1->b3"


def test_simple_minimax_final_split_override_ignores_unscored_splits() -> None:
	# White is down material: non-capture promotion a7->a8 scores -30.0, while all 4 scored
	# splits miss promotion and score -109.7 (gap 79.7 > 50.0). Nb3 + Kh1 produce 18 legal
	# splits so 14 are unscored; treating unscored splits as 0.0 would beat -30.0.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wp", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "b3", piece_id="wn", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "e6", piece_id="br1", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "f6", piece_id="br2", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "g6", piece_id="br3", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	assert sum(1 for a in actions if a.action_kind.value == "split") > 4
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:a7->a8"


def test_simple_minimax_final_split_override_uses_max_with_minimax_best_score() -> None:
	# Pa7->a8 scores 90.0 (_minimax_best_score) but _tactical_override rejects it because Nh3
	# is attacked by Pg4 (worst_loss=2.0), choosing safe non-capture regular:h3->g1 (best_score=10.0).
	# The only legal split split:h1->g1|h2 is scored at 10.3: using best_score alone makes gap -0.3
	# and overrides h3->g1, while max(_minimax_best_score, best_score)=90.0 gives gap 79.7 > 50.0.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g2", piece_id="wpg2", has_moved=True)
	_add_piece(board, PieceType.KNIGHT, Color.WHITE, "h3", piece_id="wn", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f2", piece_id="wpf2", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "f4", piece_id="wpf4", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "g5", piece_id="wpg5", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a4", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a3", piece_id="wpa3", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a5", piece_id="wpa5", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "b4", piece_id="wpb4", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a7", piece_id="wpa7", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.BLACK, "c2", piece_id="bq", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "g4", piece_id="bpg4", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=0)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:h3->g1"


def test_simple_minimax_zero_root_fallback_runs_tactical_override() -> None:
	# Re8 threatens Ke1, while Ra1xa7 captures a Black queen (>100 static score vs ~5 for Ke1).
	# When no root is scored, max(_fb_scores) selects Ra1xa7 and hangs the king; only the
	# _tactical_override call in the zero-root path rescues the king.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "e8", piece_id="br", has_moved=True)
	_add_piece(board, PieceType.QUEEN, Color.BLACK, "a7", piece_id="bq", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=500)
	decision = bot.choose_action(
		engine,
		actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert decision.diagnostics.get("used_fallback") is True
	assert decision.diagnostics.get("timeout_triggered") is True
	assert decision.action.short_label() != "regular:a1xa7"
	assert _exact_king_loss_risk(engine, decision.action) == 0.0


def test_simple_minimax_prefers_higher_probability_king_capture() -> None:
	# 1) 25% attacker branch (a8xe8, enumerated first) vs 100% attacker branch (h8xe8).
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(
		board,
		PieceType.ROOK,
		Color.WHITE,
		"a8",
		piece_id="a_wr_low",
		has_moved=True,
		branches={
			Position.from_algebraic("a8"): 0.25,
			Position.from_algebraic("a1"): 0.75,
		},
	)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "h8", piece_id="z_wr_sure", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	board.move_number = 6

	engine = QuantumChessEngine(board, seed=1)
	actions = enumerate_legal_actions(engine)
	# Confirm the 25% capture appears before the 100% capture in legal_actions.
	low_idx = next(i for i, a in enumerate(actions) if a.short_label() == "regular:a8xe8")
	high_idx = next(i for i, a in enumerate(actions) if a.short_label() == "regular:h8xe8")
	assert low_idx < high_idx

	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=5000)
	decision = bot.choose_action(engine, actions)
	assert decision.action.short_label() == "regular:h8xe8"

	# 2) Path-blocked king capture (1.0 * (1 - 0.75) * 1.0 = 0.25) vs clear 100% capture.
	blocked_board = _empty_board()
	_add_piece(blocked_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(blocked_board, PieceType.ROOK, Color.WHITE, "a8", piece_id="a_wr_blocked", has_moved=True)
	_add_piece(
		blocked_board,
		PieceType.KNIGHT,
		Color.WHITE,
		"c8",
		piece_id="wn_blocker",
		has_moved=True,
		branches={
			Position.from_algebraic("c8"): 0.75,
			Position.from_algebraic("b3"): 0.25,
		},
	)
	_add_piece(blocked_board, PieceType.ROOK, Color.WHITE, "h8", piece_id="z_wr_clear", has_moved=True)
	_add_piece(blocked_board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	blocked_board.move_number = 6

	blocked_engine = QuantumChessEngine(blocked_board, seed=1)
	blocked_actions = enumerate_legal_actions(blocked_engine)
	blocked_decision = bot.choose_action(blocked_engine, blocked_actions)
	assert blocked_decision.action.short_label() == "regular:h8xe8"


def test_simple_minimax_recapture_geometry_and_bad_trade_filter() -> None:
	from backend.ai.simple_minimax import _recapture_probability, _tactical_override

	def _check_trade(board: QuantumBoard, q_src: str = "d1") -> tuple[float, BotAction, BotAction]:
		engine = QuantumChessEngine(board, seed=1)
		actions = enumerate_legal_actions(engine)
		opp_legal = enumerate_legal_actions(engine, color=Color.BLACK)
		q_cap = next(
			a for a in actions
			if a.piece_id == "wq"
			and a.source == Position.from_algebraic(q_src)
			and a.target == Position.from_algebraic("d5")
			and a.is_capture
		)
		safe_move = next(
			a for a in actions
			if a.piece_id == "wk" and a.action_kind.value == "regular" and not a.is_capture
		)
		prob = _recapture_probability(engine, q_cap, Color.BLACK)
		# Give q_cap the highest score so only the anti-blunder filter rejects it.
		chosen = _tactical_override(
			engine,
			{q_cap: 50.0, safe_move: 0.0},
			Color.WHITE,
			q_cap,
			opp_legal,
			legal_actions=actions,
		)
		return prob, q_cap, chosen

	# 1) Recapture by a pawn (c6 defends d5) -> prob 1.0, bad trade rejected.
	pawn_board = _empty_board()
	_add_piece(pawn_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(pawn_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(pawn_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(pawn_board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(pawn_board, PieceType.PAWN, Color.BLACK, "c6", piece_id="bp_c6", has_moved=True)
	prob, q_cap, chosen = _check_trade(pawn_board)
	assert abs(prob - 1.0) <= 1e-9
	assert chosen != q_cap

	# Pawn on c4 faces the wrong way for Black -> prob 0.0, free capture allowed.
	wrong_pawn_board = _empty_board()
	_add_piece(wrong_pawn_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(wrong_pawn_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(wrong_pawn_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(wrong_pawn_board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(wrong_pawn_board, PieceType.PAWN, Color.BLACK, "c4", piece_id="bp_c4", has_moved=True)
	prob, q_cap, chosen = _check_trade(wrong_pawn_board)
	assert prob == 0.0
	assert chosen == q_cap

	# 2) Recapture by a sliding piece (rook on a5 defends d5) -> prob 1.0, rejected.
	rook_board = _empty_board()
	_add_piece(rook_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(rook_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(rook_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(rook_board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(rook_board, PieceType.ROOK, Color.BLACK, "a5", piece_id="br_a5", has_moved=True)
	prob, q_cap, chosen = _check_trade(rook_board)
	assert abs(prob - 1.0) <= 1e-9
	assert chosen != q_cap

	# Sliding piece recapturing through the square the attacker vacated (br@d1 via vacated d3).
	vacated_board = _empty_board()
	_add_piece(vacated_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(vacated_board, PieceType.QUEEN, Color.WHITE, "d3", piece_id="wq", has_moved=True)
	_add_piece(vacated_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(vacated_board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(vacated_board, PieceType.ROOK, Color.BLACK, "d1", piece_id="br_d1", has_moved=True)
	prob, q_cap, chosen = _check_trade(vacated_board, q_src="d3")
	assert abs(prob - 1.0) <= 1e-9
	assert chosen != q_cap

	# 2c) Captured piece's own other branch cannot recapture once captured.
	self_cap_board = _empty_board()
	_add_piece(self_cap_board, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(self_cap_board, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(self_cap_board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(
		self_cap_board,
		PieceType.PAWN,
		Color.BLACK,
		"d5",
		piece_id="bp_d5",
		has_moved=True,
		branches={
			Position.from_algebraic("d5"): 0.5,
			Position.from_algebraic("c6"): 0.5,
		},
	)
	prob, q_cap, chosen = _check_trade(self_cap_board)
	assert prob == 0.0
	assert chosen == q_cap

	# 3a) Blocked sliding piece (classical blocker on b5) -> prob 0.0, capture allowed.
	blocked_full = _empty_board()
	_add_piece(blocked_full, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(blocked_full, PieceType.QUEEN, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(blocked_full, PieceType.KNIGHT, Color.WHITE, "b5", piece_id="wn_b5", has_moved=True)
	_add_piece(blocked_full, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(blocked_full, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(blocked_full, PieceType.ROOK, Color.BLACK, "a5", piece_id="br_a5", has_moved=True)
	prob, q_cap, chosen = _check_trade(blocked_full)
	assert prob == 0.0
	assert chosen == q_cap

	# 3b) Partially blocked sliding piece: 75% blocker -> 25% recapture (< 0.5) -> allowed.
	# Uses rook (val 5) vs defending rook (val 5) so Priority 3 worst_loss=0 isolates _is_bad_trade.
	blocked_75 = _empty_board()
	_add_piece(blocked_75, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(blocked_75, PieceType.ROOK, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(
		blocked_75,
		PieceType.KNIGHT,
		Color.WHITE,
		"b5",
		piece_id="wn_b5",
		has_moved=True,
		branches={
			Position.from_algebraic("b5"): 0.75,
			Position.from_algebraic("b1"): 0.25,
		},
	)
	_add_piece(blocked_75, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(blocked_75, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(blocked_75, PieceType.ROOK, Color.BLACK, "a5", piece_id="br_a5", has_moved=True)
	prob, q_cap, chosen = _check_trade(blocked_75)
	assert abs(prob - 0.25) <= 1e-9
	assert chosen == q_cap

	# 3c) Partially blocked sliding piece: 50% blocker -> 50% recapture (>= 0.5) -> rejected.
	blocked_50 = _empty_board()
	_add_piece(blocked_50, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(blocked_50, PieceType.ROOK, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(
		blocked_50,
		PieceType.KNIGHT,
		Color.WHITE,
		"b5",
		piece_id="wn_b5",
		has_moved=True,
		branches={
			Position.from_algebraic("b5"): 0.5,
			Position.from_algebraic("b1"): 0.5,
		},
	)
	_add_piece(blocked_50, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(blocked_50, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(blocked_50, PieceType.ROOK, Color.BLACK, "a5", piece_id="br_a5", has_moved=True)
	prob, q_cap, chosen = _check_trade(blocked_50)
	assert abs(prob - 0.5) <= 1e-9
	assert chosen != q_cap

	# 3d) Single blocker spanning two path squares (0.5 + 0.5 = 1.0) -> fully blocked (0.0).
	blocked_split_full = _empty_board()
	_add_piece(blocked_split_full, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(blocked_split_full, PieceType.ROOK, Color.WHITE, "d1", piece_id="wq", has_moved=True)
	_add_piece(
		blocked_split_full,
		PieceType.KNIGHT,
		Color.WHITE,
		"b5",
		piece_id="wn_b5",
		has_moved=True,
		branches={
			Position.from_algebraic("b5"): 0.5,
			Position.from_algebraic("c5"): 0.5,
		},
	)
	_add_piece(blocked_split_full, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(blocked_split_full, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(blocked_split_full, PieceType.ROOK, Color.BLACK, "a5", piece_id="br_a5", has_moved=True)
	prob, q_cap, chosen = _check_trade(blocked_split_full)
	assert prob == 0.0
	assert chosen == q_cap


def test_simple_minimax_recapture_probability_ignores_attacker_path() -> None:
	from backend.ai.simple_minimax import _recapture_probability, _tactical_override

	# 1) Defender branch on attacker_path (sq in attacker_path):
	#    Rd1xd5 passes through d3; if it succeeds, br@{d3: 0.6, h8: 0.4} collapses to h8 and
	#    cannot recapture on d5 (true prob 0.0, capture allowed).
	branch_on_path = _empty_board()
	_add_piece(branch_on_path, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(branch_on_path, PieceType.ROOK, Color.WHITE, "d1", piece_id="wr", has_moved=True)
	_add_piece(branch_on_path, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(branch_on_path, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(
		branch_on_path,
		PieceType.ROOK,
		Color.BLACK,
		"d3",
		piece_id="br",
		has_moved=True,
		branches={
			Position.from_algebraic("d3"): 0.6,
			Position.from_algebraic("a8"): 0.4,
		},
	)
	eng1 = QuantumChessEngine(branch_on_path, seed=1)
	acts1 = enumerate_legal_actions(eng1)
	opp1 = enumerate_legal_actions(eng1, color=Color.BLACK)
	cap1 = next(a for a in acts1 if a.short_label() == "regular:d1xd5")
	safe1 = next(a for a in acts1 if a.piece_id == "wk" and a.action_kind.value == "regular")
	assert _recapture_probability(eng1, cap1, Color.BLACK) == 0.0
	assert _tactical_override(
		eng1, {cap1: 50.0, safe1: 0.0}, Color.WHITE, cap1, opp1, legal_actions=acts1
	) == cap1

	# 2) Blocker on attacker_path (ignore_squares=attacker_path):
	#    Rd2xd5 passes through d4; if it succeeds, wn@{d4: 0.75, b1: 0.25} is observed absent
	#    at d4, leaving Black Rd1 a 100% clear path via d2/d3/d4 to recapture on d5 (rejected).
	blocker_on_path = _empty_board()
	_add_piece(blocker_on_path, PieceType.KING, Color.WHITE, "h1", piece_id="wk", has_moved=True)
	_add_piece(blocker_on_path, PieceType.ROOK, Color.WHITE, "d2", piece_id="wr", has_moved=True)
	_add_piece(
		blocker_on_path,
		PieceType.KNIGHT,
		Color.WHITE,
		"d4",
		piece_id="wn_blk",
		has_moved=True,
		branches={
			Position.from_algebraic("d4"): 0.75,
			Position.from_algebraic("b1"): 0.25,
		},
	)
	_add_piece(blocker_on_path, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(blocker_on_path, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
	_add_piece(blocker_on_path, PieceType.ROOK, Color.BLACK, "d1", piece_id="br_d1", has_moved=True)
	eng2 = QuantumChessEngine(blocker_on_path, seed=1)
	acts2 = enumerate_legal_actions(eng2)
	opp2 = enumerate_legal_actions(eng2, color=Color.BLACK)
	cap2 = next(a for a in acts2 if a.short_label() == "regular:d2xd5")
	safe2 = next(a for a in acts2 if a.piece_id == "wk" and a.action_kind.value == "regular")
	assert abs(_recapture_probability(eng2, cap2, Color.BLACK) - 1.0) <= 1e-9
	assert _tactical_override(
		eng2, {cap2: 50.0, safe2: 0.0}, Color.WHITE, cap2, opp2, legal_actions=acts2
	) != cap2


def test_simple_minimax_recapture_probability_en_passant() -> None:
	from backend.ai.simple_minimax import _recapture_probability

	def _ep_board(*extra, bp_branches=None) -> QuantumBoard:
		board = _empty_board()
		_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
		_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.WHITE, "e5", piece_id="wp_e5", has_moved=True)
		_add_piece(
			board,
			PieceType.PAWN,
			Color.BLACK,
			"d5",
			piece_id="bp_d5",
			has_moved=True,
			branches=bp_branches,
		)
		for piece_type, color, sq, pid in extra:
			_add_piece(board, piece_type, color, sq, piece_id=pid, has_moved=True)
		board.en_passant.target_square = Position.from_algebraic("d6")
		board.en_passant.capture_square = Position.from_algebraic("d5")
		board.en_passant.pawn_piece_id = "bp_d5"
		return board

	# 1) Black pawn on c7 recaptures on the en passant landing square d6 -> prob 1.0.
	eng_pawn = QuantumChessEngine(_ep_board((PieceType.PAWN, Color.BLACK, "c7", "bp_c7")), seed=1)
	ep_pawn = next(
		a for a in enumerate_legal_actions(eng_pawn)
		if a.piece_id == "wp_e5" and a.is_capture and a.target == Position.from_algebraic("d6")
	)
	assert abs(_recapture_probability(eng_pawn, ep_pawn, Color.BLACK) - 1.0) <= 1e-9
	assert apply_action(eng_pawn, ep_pawn).capture_succeeded is True
	assert any(
		a.is_capture and a.target == Position.from_algebraic("d6")
		for a in enumerate_legal_actions(eng_pawn)
	)

	# 2) Black pawn on c6 guards d5 (captured square), not d6 (landing square) -> prob 0.0.
	eng_miss = QuantumChessEngine(_ep_board((PieceType.PAWN, Color.BLACK, "c6", "bp_c6")), seed=1)
	ep_miss = next(
		a for a in enumerate_legal_actions(eng_miss)
		if a.piece_id == "wp_e5" and a.is_capture and a.target == Position.from_algebraic("d6")
	)
	assert _recapture_probability(eng_miss, ep_miss, Color.BLACK) == 0.0
	assert apply_action(eng_miss, ep_miss).capture_succeeded is True
	assert not any(
		a.is_capture and a.target == Position.from_algebraic("d6")
		for a in enumerate_legal_actions(eng_miss)
	)

	# 3) Black rook on d1 recaptures on d6 through the cleared en passant capture square d5 -> 1.0.
	eng_rook = QuantumChessEngine(_ep_board((PieceType.ROOK, Color.BLACK, "d1", "br_d1")), seed=1)
	ep_rook = next(
		a for a in enumerate_legal_actions(eng_rook)
		if a.piece_id == "wp_e5" and a.is_capture and a.target == Position.from_algebraic("d6")
	)
	assert abs(_recapture_probability(eng_rook, ep_rook, Color.BLACK) - 1.0) <= 1e-9
	assert apply_action(eng_rook, ep_rook).capture_succeeded is True
	assert any(
		a.piece_id == "br_d1" and a.is_capture and a.target == Position.from_algebraic("d6")
		for a in enumerate_legal_actions(eng_rook)
	)

	# 4) Split en passant victim bp_d5@{d5: 0.5, c7: 0.5} cannot recapture with its own c7 branch.
	eng_self = QuantumChessEngine(
		_ep_board(
			bp_branches={
				Position.from_algebraic("d5"): 0.5,
				Position.from_algebraic("c7"): 0.5,
			}
		),
		seed=1,
	)
	ep_self = next(
		a for a in enumerate_legal_actions(eng_self)
		if a.piece_id == "wp_e5" and a.is_capture and a.target == Position.from_algebraic("d6")
	)
	assert _recapture_probability(eng_self, ep_self, Color.BLACK) == 0.0


def test_simple_minimax_opening_book_does_not_sleep_and_reports_honest_determinism() -> None:
	# 1) Opening book must never sleep on the calling thread.
	start_engine = QuantumChessEngine(seed=1)
	start_actions = enumerate_legal_actions(start_engine)
	book_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=500)
	with unittest.mock.patch("backend.ai.simple_minimax.time.sleep") as mock_sleep:
		book_decision = book_bot.choose_action(start_engine, start_actions)
	mock_sleep.assert_not_called()
	assert book_decision.diagnostics.get("search_mode") == "opening_book"
	assert book_decision.diagnostics.get("deterministic") is True

	# Small non-book position for search-limit tests.
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "d2", piece_id="wp", has_moved=True)
	_add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.ROOK, Color.BLACK, "h8", piece_id="br", has_moved=True)
	board.move_number = 6
	engine = QuantumChessEngine(board, seed=3)
	actions = enumerate_legal_actions(engine)

	# 2) move_time_limit_ms=0 and None both mean unlimited (not 500 ms), even if clock advances > 1s.
	for limit in (0, None):
		tick = {"t": 0.0}

		def advancing_clock() -> float:
			tick["t"] += 2.0
			return tick["t"]

		unlimited_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=3, move_time_limit_ms=limit)
		with unittest.mock.patch("backend.ai.simple_minimax.time.perf_counter", side_effect=advancing_clock):
			decision = unlimited_bot.choose_action(engine, actions)
		assert decision.diagnostics.get("budget_ms") is None
		assert decision.diagnostics.get("timeout_triggered") is False
		assert decision.diagnostics.get("deterministic") is True

	# 3) Explicit deadline_at_monotonic still applies when max_move_time_ms is None,
	#    and cutting search short reports deterministic=False (both fallback and partial search).
	deadline_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=3, move_time_limit_ms=None)
	fb_decision = deadline_bot.choose_action(
		engine,
		actions,
		deadline_at_monotonic=time.perf_counter(),
	)
	assert fb_decision.diagnostics.get("timeout_triggered") is True
	assert fb_decision.diagnostics.get("deterministic") is False

	# Trigger timeout right after the first root finishes so the normal return path fires.
	partial_bot = build_controller("simple_minimax_v1", Color.WHITE, seed=3, move_time_limit_ms=500)
	orig_sim = partial_bot._simulate_outcomes
	sim_calls = {"n": 0}
	clock_state = {"expired": False}

	def counting_sim(eng, act):
		res = orig_sim(eng, act)
		sim_calls["n"] += 1
		# After root #1 and all its replies finish (<= 25 calls), expire the clock.
		if sim_calls["n"] >= 30:
			clock_state["expired"] = True
		return res

	def partial_clock() -> float:
		return 10.0 if clock_state["expired"] else 0.0

	with (
		unittest.mock.patch.object(partial_bot, "_simulate_outcomes", side_effect=counting_sim),
		unittest.mock.patch("backend.ai.simple_minimax.time.perf_counter", side_effect=partial_clock),
	):
		partial_decision = partial_bot.choose_action(engine, actions)
	assert partial_decision.diagnostics.get("used_fallback") is False
	assert partial_decision.diagnostics.get("root_evaluated", 0) >= 1
	assert partial_decision.diagnostics.get("timeout_triggered") is True
	assert partial_decision.diagnostics.get("deterministic") is False


def test_public_bots_same_seed_no_limit_match_move_for_move() -> None:
	def _compact_position() -> QuantumBoard:
		board = _empty_board()
		_add_piece(board, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.WHITE, "a2", piece_id="wp_a2", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.WHITE, "b2", piece_id="wp_b2", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.WHITE, "e4", piece_id="wp_e4", has_moved=True)
		_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.BLACK, "g7", piece_id="bp_g7", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.BLACK, "h7", piece_id="bp_h7", has_moved=True)
		_add_piece(board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp_d5", has_moved=True)
		board.move_number = 6
		return board

	for bot_key in automated_controller_keys():
		config = MatchConfig(
			white_controller_key=bot_key,
			black_controller_key=bot_key,
			seed=42,
			max_full_moves=7,  # starts at move_number=6 -> runs 4 plies (2 full moves)
			move_time_limit_ms=0,
		)
		first = SimulationRunner(
			config,
			engine=QuantumChessEngine(board=_compact_position(), sampler=RandomBernoulliSampler(seed=42)),
		).run()
		second = SimulationRunner(
			config,
			engine=QuantumChessEngine(board=_compact_position(), sampler=RandomBernoulliSampler(seed=42)),
		).run()

		assert len(first.action_records) >= 4
		assert [r.action for r in first.action_records] == [r.action for r in second.action_records]
		assert [r.notation for r in first.action_records] == [r.notation for r in second.action_records]
		assert [r.chosen_score for r in first.action_records] == [r.chosen_score for r in second.action_records]
		assert first.final_board_state == second.final_board_state


def test_setup_screen_removes_off_move_time_limit_and_defaults_to_250ms() -> None:
	os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
	os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
	import pygame

	from frontend.pygame_app import AppSettings, GameSetupScreen

	pygame.init()
	setup = GameSetupScreen(pygame.display.set_mode((1280, 720)), AppSettings())
	assert None not in setup.move_time_limit_options
	assert setup.move_time_limit_options[setup.move_time_limit_index] == 250
	assert setup._build_match_config().move_time_limit_ms == 250
	assert setup.move_time_limit_button.text == "Move Limit: 250 ms"
	for idx in range(len(setup.move_time_limit_options)):
		setup.move_time_limit_index = idx
		setup._refresh_labels()
		assert setup.move_time_limit_options[idx] is not None
		assert "Off" not in setup.move_time_limit_button.text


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


def _compact_quantum_duel_board() -> QuantumBoard:
	board = _empty_board()
	_add_piece(board, PieceType.KING, Color.WHITE, "a1", piece_id="wk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.WHITE, "a2", piece_id="wpa", has_moved=True)
	_add_piece(
		board,
		PieceType.PAWN,
		Color.WHITE,
		"b2",
		piece_id="wpb",
		has_moved=True,
		branches={
			Position.from_algebraic("b2"): 0.5,
			Position.from_algebraic("c4"): 0.5,
		},
	)
	_add_piece(board, PieceType.KING, Color.BLACK, "h8", piece_id="bk", has_moved=True)
	_add_piece(board, PieceType.PAWN, Color.BLACK, "h7", piece_id="bph", has_moved=True)
	_add_piece(
		board,
		PieceType.PAWN,
		Color.BLACK,
		"g7",
		piece_id="bpg",
		has_moved=True,
		branches={
			Position.from_algebraic("g7"): 0.5,
			Position.from_algebraic("d5"): 0.5,
		},
	)
	return board


def _run_three_phase_match(runner: SimulationRunner):
	while not runner.match_finished:
		prepared = runner.prepare_bot_turn()
		if prepared is None:
			break
		decision = SimulationRunner.think_bot_turn(prepared)
		outcome = runner.accept_bot_turn(prepared, decision)
		assert outcome.success
	return runner.result


def test_bot_turn_three_phases_match_base_seeded_matches() -> None:
	# Baseline move sequences recorded from the original SimulationRunner before W3.6.
	expected_compact = {
		"heuristic_v2": [
			("regular:c4xd5", "X:c4xd5", False),
			("regular:h8->g8", "C:h8->g8", None),
			("regular:a1->b1", "C:a1->b1", None),
			("split:g8->f7|f8", "S:g8->f7|f8", None),
		],
		"simple_minimax_v1": [
			("regular:c4xd5", "X:c4xd5", False),
			("regular:d5->d4", "C:d5->d4", None),
			("regular:a1->b1", "C:a1->b1", None),
			("regular:d4->d3", "C:d4->d3", None),
		],
	}

	for bot_key, expected_moves in expected_compact.items():
		config = MatchConfig(
			white_controller_key=bot_key,
			black_controller_key=bot_key,
			seed=17,
			max_full_moves=2,
			move_time_limit_ms=None,
		)
		cli_runner = SimulationRunner(
			config,
			engine=QuantumChessEngine(_compact_quantum_duel_board(), sampler=RandomBernoulliSampler(seed=17)),
		)
		cli_result = cli_runner.run()

		phased_runner = SimulationRunner(
			config,
			engine=QuantumChessEngine(_compact_quantum_duel_board(), sampler=RandomBernoulliSampler(seed=17)),
		)
		phased_result = _run_three_phase_match(phased_runner)

		cli_moves = [
			(record.action.short_label(), record.notation, record.capture_succeeded)
			for record in cli_result.action_records
		]
		phased_moves = [
			(record.action.short_label(), record.notation, record.capture_succeeded)
			for record in phased_result.action_records
		]

		assert cli_moves == expected_moves
		assert phased_moves == expected_moves
		assert cli_result.result_type == phased_result.result_type == "max_full_moves"
		assert cli_result.final_board_state == phased_result.final_board_state

	# Also verify standard start-board seeded matches (runner-owned engine & controller seeds).
	expected_start = {
		("simple_minimax_v1", 2): [
			("regular:e2->e4", "C:e2->e4", None),
			("split:g8->f6|h6", "S:g8->f6|h6", None),
			("split:g1->f3|h3", "S:g1->f3|h3", None),
			("regular:d7->d5", "C:d7->d5", None),
		],
		("random_v1", 3): [
			("regular:b2->b3", "C:b2->b3", None),
			("regular:g8->f6", "C:g8->f6", None),
			("regular:f2->f4", "C:f2->f4", None),
			("regular:g7->g5", "C:g7->g5", None),
			("regular:e2->e4", "C:e2->e4", None),
			("split:f8->g7|h6", "S:f8->g7|h6", None),
		],
	}
	for (bot_key, max_full_moves), expected_moves in expected_start.items():
		config = MatchConfig(
			white_controller_key=bot_key,
			black_controller_key=bot_key,
			seed=17,
			max_full_moves=max_full_moves,
			move_time_limit_ms=None,
		)
		cli_result = SimulationRunner(config).run()
		phased_result = _run_three_phase_match(SimulationRunner(config))

		assert [
			(record.action.short_label(), record.notation, record.capture_succeeded)
			for record in cli_result.action_records
		] == expected_moves
		assert [
			(record.action.short_label(), record.notation, record.capture_succeeded)
			for record in phased_result.action_records
		] == expected_moves


def test_bot_turn_worker_thread_never_touches_live_board_or_sampler() -> None:
	class _MainThreadOnlyBoard(QuantumBoard):
		def __init__(self, source_board: QuantumBoard, owner_thread_id: int) -> None:
			object.__setattr__(self, "_owner_thread_id", owner_thread_id)
			object.__setattr__(self, "_guard_enabled", False)
			for key, value in source_board.__getstate__().items():
				object.__setattr__(self, key, copy.deepcopy(value))
			object.__setattr__(self, "_guard_enabled", True)

		def _check_thread(self, attr_name: str) -> None:
			if (
				object.__getattribute__(self, "_guard_enabled")
				and threading.get_ident() != object.__getattribute__(self, "_owner_thread_id")
			):
				raise AssertionError(f"Worker thread touched live board attribute {attr_name!r}")

		def __getattribute__(self, name: str):
			if name not in ("_owner_thread_id", "_guard_enabled", "_check_thread"):
				object.__getattribute__(self, "_check_thread")(name)
			return object.__getattribute__(self, name)

		def __setattr__(self, name: str, value) -> None:
			if name not in ("_owner_thread_id", "_guard_enabled"):
				object.__getattribute__(self, "_check_thread")(name)
			object.__setattr__(self, name, value)

		def __getstate__(self):
			state = super().__getstate__()
			state.pop("_owner_thread_id", None)
			state.pop("_guard_enabled", None)
			return state

		def __deepcopy__(self, memo):
			object.__getattribute__(self, "_check_thread")("__deepcopy__")
			plain = QuantumBoard.__new__(QuantumBoard)
			memo[id(self)] = plain
			for key, value in self.__getstate__().items():
				setattr(plain, key, copy.deepcopy(value, memo))
			return plain

	class _MainThreadOnlySampler:
		def __init__(self, seed: int, owner_thread_id: int) -> None:
			self._inner = RandomBernoulliSampler(seed=seed)
			self._owner_thread_id = owner_thread_id
			self.calls = 0

		def bernoulli(self, probability: float) -> bool:
			if threading.get_ident() != self._owner_thread_id:
				raise AssertionError("Worker thread touched live engine sampler")
			self.calls += 1
			return self._inner.bernoulli(probability)

	class _MutatingWorkerBot:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Mutating Bot", "strategy_name": "mut"})()

		def choose_action(self, engine, legal_actions, *, deadline_at_monotonic=None):
			# Exercise board occupancy index, enumeration, mutation, and sampler draws on the clone.
			_ = enumerate_legal_actions(engine)
			with engine.board.occupancy_index():
				_ = engine.board.pieces_at(Position.from_algebraic("a1"))
			_ = engine.sampler.bernoulli(0.5)
			chosen = legal_actions[0]
			apply_action(engine, chosen)
			legal_actions.clear()
			return BotDecision(chosen, 1.0, 1, 2.5)

	main_thread_id = threading.get_ident()

	def _run_in_worker(fn):
		box: dict[str, object] = {}

		def _target():
			try:
				box["result"] = fn()
			except BaseException as exc:
				box["error"] = exc

		worker = threading.Thread(target=_target, daemon=True)
		worker.start()
		worker.join(timeout=15.0)
		assert not worker.is_alive()
		return box

	# Sanity check that the guard genuinely fires if a worker touches the live board.
	probe_board = _MainThreadOnlyBoard(_compact_quantum_duel_board(), main_thread_id)
	probe_box = _run_in_worker(lambda: probe_board.turn)
	assert isinstance(probe_box.get("error"), AssertionError)

	for bot_key in ("heuristic_v2", "simple_minimax_v1", "mutating_custom"):
		live_board = _MainThreadOnlyBoard(_compact_quantum_duel_board(), main_thread_id)
		live_sampler = _MainThreadOnlySampler(seed=17, owner_thread_id=main_thread_id)
		engine = QuantumChessEngine(live_board, sampler=live_sampler)
		config = MatchConfig(
			white_controller_key="heuristic_v2" if bot_key == "mutating_custom" else bot_key,
			black_controller_key="random_v1",
			seed=17,
			move_time_limit_ms=250,
		)
		runner = SimulationRunner(config, engine=engine)
		if bot_key == "mutating_custom":
			runner.white_controller = _MutatingWorkerBot()

		prepared = runner.prepare_bot_turn()
		assert prepared is not None
		assert prepared.engine is not runner.engine
		assert prepared.engine.board is not runner.engine.board
		assert prepared.engine.sampler is not runner.engine.sampler
		assert prepared.engine.entanglement is not runner.engine.entanglement

		live_snapshot_before = serialize_quantum_board(runner.engine.board)
		sampler_calls_before = live_sampler.calls

		worker_box = _run_in_worker(lambda p=prepared: SimulationRunner.think_bot_turn(p))
		assert "error" not in worker_box, f"Worker failed for {bot_key}: {worker_box['error']}"
		decision = worker_box["result"]

		assert live_sampler.calls == sampler_calls_before
		assert serialize_quantum_board(runner.engine.board) == live_snapshot_before
		assert runner.engine.board._occupancy_index is None

		outcome = runner.accept_bot_turn(prepared, decision)
		assert outcome.success
		assert len(runner.action_records) == 1


def test_a_prepared_turn_belongs_to_one_match_and_one_ply() -> None:
	config = MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=21)
	runner = SimulationRunner(config)

	def shuffle_knights() -> None:
		for label in ("regular:g1->f3", "regular:g8->f6", "regular:f3->g1", "regular:f6->g8"):
			action = next(action for action in runner.available_actions() if action.short_label() == label)
			assert runner.apply_action(action).success

	foreign = SimulationRunner(config).prepare_bot_turn()  # same ply and position, another match
	assert runner.prepare_bot_turn().position_key == foreign.position_key
	assert not runner.is_prepared_current(foreign)

	shuffle_knights()
	earlier = runner.prepare_bot_turn()
	assert runner.is_prepared_current(earlier)
	shuffle_knights()
	assert runner.prepare_bot_turn().position_key == earlier.position_key  # the same position, four plies later
	assert not runner.is_prepared_current(earlier)


def test_bot_turn_refuses_stale_prepared_and_illegal_actions_without_mutating_match() -> None:
	def _snapshot_match(runner: SimulationRunner):
		return (
			runner.match_finished,
			runner.result,
			len(runner.action_records),
			runner.white_summary.turns,
			runner.black_summary.turns,
			dict(runner._repetition_counts),
			serialize_quantum_board(runner.engine.board),
		)

	# 1) Stale prepared object after another move was applied, and double-accept after applying once.
	runner = SimulationRunner(
		MatchConfig(
			white_controller_key="random_v1",
			black_controller_key="random_v1",
			seed=21,
			max_full_moves=4,
		)
	)
	prepared_ply0 = runner.prepare_bot_turn()
	assert prepared_ply0 is not None
	decision_ply0 = SimulationRunner.think_bot_turn(prepared_ply0)

	first_outcome = runner.accept_bot_turn(prepared_ply0, decision_ply0)
	assert first_outcome.success
	after_first = _snapshot_match(runner)

	duplicate_outcome = runner.accept_bot_turn(prepared_ply0, decision_ply0)
	assert duplicate_outcome.success is False
	assert _snapshot_match(runner) == after_first

	# 2) Stale after match already moved on (another move applied before accept).
	prepared_ply1 = runner.prepare_bot_turn()
	assert prepared_ply1 is not None
	decision_ply1 = SimulationRunner.think_bot_turn(prepared_ply1)
	other_action = next(action for action in prepared_ply1.legal_actions if action != decision_ply1.action)
	assert runner.apply_action(other_action).success
	after_other = _snapshot_match(runner)

	stale_outcome = runner.accept_bot_turn(prepared_ply1, decision_ply1)
	assert stale_outcome.success is False
	assert _snapshot_match(runner) == after_other

	# 3) Prepared object from another runner instance is refused.
	other_runner = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=21)
	)
	other_prepared = other_runner.prepare_bot_turn()
	assert other_prepared is not None
	other_decision = SimulationRunner.think_bot_turn(other_prepared)
	before_foreign = _snapshot_match(runner)
	foreign_outcome = runner.accept_bot_turn(other_prepared, other_decision)
	assert foreign_outcome.success is False
	assert _snapshot_match(runner) == before_foreign

	# 4) Replay pause/resume round-trip: refused while viewing older snapshot, accepted once on resume.
	prepared_pause = runner.prepare_bot_turn()
	assert prepared_pause is not None
	decision_pause = SimulationRunner.think_bot_turn(prepared_pause)
	live_snapshot = serialize_quantum_board(runner.engine.board)
	older_snapshot = runner.action_records[0].board_state

	runner.engine.board = deserialize_quantum_board(older_snapshot)
	runner.engine.entanglement = EntanglementManager(runner.engine.board)
	while_paused_snapshot = _snapshot_match(runner)
	paused_outcome = runner.accept_bot_turn(prepared_pause, decision_pause)
	assert paused_outcome.success is False
	assert _snapshot_match(runner) == while_paused_snapshot

	runner.engine.board = deserialize_quantum_board(live_snapshot)
	runner.engine.entanglement = EntanglementManager(runner.engine.board)
	resumed_outcome = runner.accept_bot_turn(prepared_pause, decision_pause)
	assert resumed_outcome.success is True
	after_resumed = _snapshot_match(runner)
	assert runner.accept_bot_turn(prepared_pause, decision_pause).success is False
	assert _snapshot_match(runner) == after_resumed

	# 5) Stale after finalize_aborted().
	prepared_before_abort = runner.prepare_bot_turn()
	assert prepared_before_abort is not None
	decision_before_abort = SimulationRunner.think_bot_turn(prepared_before_abort)
	runner.finalize_aborted()
	after_abort = _snapshot_match(runner)
	aborted_outcome = runner.accept_bot_turn(prepared_before_abort, decision_before_abort)
	assert aborted_outcome.success is False
	assert _snapshot_match(runner) == after_abort

	# 6) Action no longer legal at accept (both board mutation and illegal decision) refused cleanly.
	fresh_runner = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=33)
	)
	fresh_prepared = fresh_runner.prepare_bot_turn()
	assert fresh_prepared is not None
	sample = fresh_prepared.legal_actions[0]
	illegal_decision = BotDecision(
		action=BotAction(
			action_kind=sample.action_kind,
			piece_id="missing_piece",
			source=sample.source,
			target=sample.target,
			secondary=sample.secondary,
			is_capture=sample.is_capture,
		),
		chosen_score=None,
		candidate_count=1,
		decision_time_ms=0.5,
	)
	before_illegal = _snapshot_match(fresh_runner)
	illegal_outcome = fresh_runner.accept_bot_turn(fresh_prepared, illegal_decision)
	assert illegal_outcome.success is False
	assert _snapshot_match(fresh_runner) == before_illegal

	# Mutate the live board so a previously legal action is no longer legal.
	valid_decision = SimulationRunner.think_bot_turn(fresh_prepared)
	fresh_runner.engine.board.remove_piece(valid_decision.action.piece_id)
	before_mutated = _snapshot_match(fresh_runner)
	mutated_outcome = fresh_runner.accept_bot_turn(fresh_prepared, valid_decision)
	assert mutated_outcome.success is False
	assert _snapshot_match(fresh_runner) == before_mutated

	# 7) An action the position does not offer is rejected even if the position stamp matches,
	#    and a legal merge move is accepted through all three phases.
	merge_board = _empty_board()
	_add_piece(merge_board, PieceType.KING, Color.WHITE, "e1", piece_id="wk", has_moved=True)
	_add_piece(merge_board, PieceType.KING, Color.BLACK, "e8", piece_id="bk", has_moved=True)
	_add_piece(
		merge_board,
		PieceType.KNIGHT,
		Color.WHITE,
		"b1",
		piece_id="wn",
		has_moved=True,
		branches={
			Position.from_algebraic("b1"): 0.5,
			Position.from_algebraic("c3"): 0.5,
		},
	)
	merge_runner = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=41),
		engine=QuantumChessEngine(merge_board, sampler=RandomBernoulliSampler(seed=41)),
	)
	merge_prepared = merge_runner.prepare_bot_turn()
	assert merge_prepared is not None
	regular_action = next(a for a in merge_prepared.legal_actions if a.action_kind.value == "regular")
	merge_action = next(a for a in merge_prepared.legal_actions if a.action_kind.value == "merge")

	before_live_reject = _snapshot_match(merge_runner)
	live_reject = merge_runner.accept_bot_turn(
		merge_prepared,
		BotDecision(replace(regular_action, piece_id="bk"), None, 1, 0.2),
	)
	assert live_reject.success is False
	assert _snapshot_match(merge_runner) == before_live_reject

	merge_outcome = merge_runner.accept_bot_turn(
		merge_prepared,
		BotDecision(merge_action, None, 1, 0.2),
	)
	assert merge_outcome.success is True
	assert merge_runner.white_summary.merge_actions == 1


def test_bot_turn_exception_in_think_propagates_and_leaves_runner_usable() -> None:
	class _BoomController:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Boom Bot", "strategy_name": "boom"})()

		def choose_action(self, engine, legal_actions, *, deadline_at_monotonic=None):
			raise RuntimeError("worker search failed")

	# Case 1: failure on ply 0 in a worker thread.
	runner = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=7)
	)
	runner.white_controller = _BoomController()
	prepared = runner.prepare_bot_turn()
	assert prepared is not None

	caught: list[BaseException] = []

	def _worker():
		try:
			SimulationRunner.think_bot_turn(prepared)
		except BaseException as exc:
			caught.append(exc)

	thread = threading.Thread(target=_worker, daemon=True)
	thread.start()
	thread.join(timeout=5.0)
	assert not thread.is_alive()
	assert len(caught) == 1
	assert isinstance(caught[0], RuntimeError)
	assert str(caught[0]) == "worker search failed"

	assert not runner.match_finished
	assert runner.result is None
	assert runner.action_records == []
	assert runner.white_summary.turns == 0

	aborted = runner.finalize_aborted()
	assert aborted.result_type == "aborted"
	assert aborted.winner is None
	assert aborted.total_plies == 0
	assert runner.match_finished

	# Case 2: failure after one committed ply preserves prior record on finalize_aborted().
	runner_mid = SimulationRunner(
		MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=8)
	)
	runner_mid.black_controller = _BoomController()
	runner_mid.step()
	assert len(runner_mid.action_records) == 1

	prepared_black = runner_mid.prepare_bot_turn()
	assert prepared_black is not None
	try:
		SimulationRunner.think_bot_turn(prepared_black)
	except RuntimeError as exc:
		assert str(exc) == "worker search failed"
	else:
		raise AssertionError("Expected RuntimeError from think_bot_turn")

	assert not runner_mid.match_finished
	aborted_mid = runner_mid.finalize_aborted()
	assert aborted_mid.result_type == "aborted"
	assert aborted_mid.winner is None
	assert aborted_mid.total_plies == 1
	assert len(aborted_mid.action_records) == 1


def test_bot_turn_deadline_starts_at_think_not_prepare() -> None:
	received_deadlines: list[object] = []

	class _DeadlineRecorder:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Recorder", "strategy_name": "rec"})()

		def choose_action(self, engine, legal_actions, *, deadline_at_monotonic=None):
			received_deadlines.append(deadline_at_monotonic)
			return BotDecision(legal_actions[0], 0.0, len(legal_actions), 12.5)

	class _LegacyTwoArgBot:
		agent_identity = type("Agent", (), {"kind": "bot", "name": "Legacy", "strategy_name": "leg"})()

		def __init__(self) -> None:
			self.calls = 0

		def choose_action(self, engine, legal_actions):
			self.calls += 1
			return BotDecision(legal_actions[0], None, len(legal_actions), 3.25)

	clock = {"now": 100.0}

	def _fake_perf_counter() -> float:
		return clock["now"]

	with unittest.mock.patch("backend.ai.simulation.time.perf_counter", side_effect=_fake_perf_counter):
		runner = SimulationRunner(
			MatchConfig(
				white_controller_key="random_v1",
				black_controller_key="random_v1",
				seed=19,
				move_time_limit_ms=250,
			)
		)
		runner.white_controller = _DeadlineRecorder()
		legacy_bot = _LegacyTwoArgBot()
		runner.black_controller = legacy_bot

		prepared = runner.prepare_bot_turn()
		assert prepared is not None

		# Simulate 5 seconds elapsing between prepare (GUI) and think (worker start).
		clock["now"] = 105.0
		decision = SimulationRunner.think_bot_turn(prepared)
		assert len(received_deadlines) == 1
		assert abs(received_deadlines[0] - 105.25) <= 1e-9

		# Waiting before accept (e.g. bot_delay_ms or pause) must not inflate decision_time_ms.
		clock["now"] = 112.0
		outcome = runner.accept_bot_turn(prepared, decision)
		assert outcome.success
		assert abs(runner.action_records[-1].decision_time_ms - 12.5) <= 1e-9
		assert abs(runner.white_summary.decision_time_total_ms - 12.5) <= 1e-9

		# Legacy 2-argument controller works without deadline kwarg or touching runner state in think.
		prepared_black = runner.prepare_bot_turn()
		assert prepared_black is not None
		assert prepared_black.accepts_deadline is False
		clock["now"] = 120.0
		decision_black = SimulationRunner.think_bot_turn(prepared_black)
		assert legacy_bot.calls == 1
		assert runner.accept_bot_turn(prepared_black, decision_black).success
		assert abs(runner.action_records[-1].decision_time_ms - 3.25) <= 1e-9

		# Unlimited time limit passes deadline_at_monotonic=None.
		unlimited_runner = SimulationRunner(
			MatchConfig(
				white_controller_key="random_v1",
				black_controller_key="random_v1",
				seed=19,
				move_time_limit_ms=None,
			)
		)
		unlimited_runner.white_controller = _DeadlineRecorder()
		prepared_unlimited = unlimited_runner.prepare_bot_turn()
		assert prepared_unlimited is not None
		clock["now"] = 130.0
		_ = SimulationRunner.think_bot_turn(prepared_unlimited)
		assert received_deadlines[-1] is None


def _undo_state(runner: SimulationRunner) -> tuple:
	return (
		serialize_quantum_board(runner.engine.board),
		replace(runner.white_summary),
		replace(runner.black_summary),
		[record.notation for record in runner.action_records],
		dict(runner._repetition_counts),
	)


def test_undo_restores_the_records_summaries_and_repetition_counts() -> None:
	runner = SimulationRunner(MatchConfig(seed=3))
	earlier = []
	for _ in range(6):
		earlier.append(_undo_state(runner))
		assert runner.apply_action(runner.available_actions()[-1]).success

	while earlier:
		assert runner.undo_last_action()
		assert _undo_state(runner) == earlier.pop()
	assert not runner.undo_last_action()


def test_only_an_unfinished_two_human_match_can_be_undone() -> None:
	bots = SimulationRunner(MatchConfig("random_v1", "random_v1", seed=3))
	bots.step()
	mixed = SimulationRunner(MatchConfig("human", "random_v1", seed=3))
	mixed.apply_action(mixed.available_actions()[0])
	finished = SimulationRunner(MatchConfig(seed=3))
	finished.apply_action(finished.available_actions()[0])
	finished.finalize_aborted()

	for runner in (bots, mixed, finished):
		assert not runner.undo_last_action()
		assert len(runner.action_records) == len(runner.engine.board.move_log) == 1
	assert not bots._undo_stack and not mixed._undo_stack  # bot matches keep no copies


def run_all_tests():
	"""Run the AI simulation tests."""
	test_enumerator_includes_castling_split_castling_and_merge()
	test_enumerator_includes_pass_through_en_passant_and_promotion_actions()
	test_simulation_runner_is_seed_reproducible()
	test_simulation_runner_detects_no_legal_actions()
	test_illegal_bot_actions_are_converted_into_losses()
	test_heuristic_bot_prefers_promotion()
	test_automated_controller_catalog_exposes_public_bots()
	test_removed_bots_are_gone_from_the_catalog()
	test_heuristic_v2_prefers_promotion()
	test_heuristic_v2_matches_strict_maximin()
	test_heuristic_v2_takes_free_king_at_250ms()
	test_heuristic_v2_never_reports_partly_searched_move_as_scored()
	test_heuristic_v2_returns_legal_move_with_1ms_limit()
	test_heuristic_v2_version_outcomes_and_anti_repetition()
	test_heuristic_v2_step1_king_risk_saves_attacked_king()
	test_heuristic_v2_timed_replies_prioritize_opponent_promotion()
	test_heuristic_v2_step1_promotion_by_capture_avoids_ranked_outside_top_12()
	test_heuristic_v2_step1_promotion_threat_geometry()
	test_heuristic_v2_timed_min_over_replies_decides_move()
	test_heuristic_v2_timed_outcome_probabilities_decide_move_and_score()
	test_heuristic_v2_timed_falls_back_from_losing_root_on_timeout()
	test_simple_minimax_prefers_promotion()
	test_simple_minimax_considers_all_action_types()
	test_simple_minimax_uses_expected_value_for_low_probability_capture()
	test_simple_minimax_decision_debug_has_required_fields()
	test_simple_minimax_timeout_fallback_prioritizes_capture()
	test_simple_minimax_branch_limits_preserve_splits_and_prune_stale_rules()
	test_simple_minimax_takes_free_queen_instead_of_unscored_split()
	test_simple_minimax_zero_score_fallback_uses_tactical_safety()
	test_simple_minimax_zero_root_fallback_uses_static_scores()
	test_simple_minimax_final_split_override_does_not_restore_tactically_rejected_split()
	test_simple_minimax_final_split_override_preserves_capture()
	test_simple_minimax_final_split_override_respects_king_in_danger()
	test_simple_minimax_final_split_override_margin_blocks_piece_loss()
	test_simple_minimax_final_split_override_ignores_unscored_splits()
	test_simple_minimax_final_split_override_uses_max_with_minimax_best_score()
	test_simple_minimax_zero_root_fallback_runs_tactical_override()
	test_simple_minimax_prefers_higher_probability_king_capture()
	test_simple_minimax_recapture_geometry_and_bad_trade_filter()
	test_simple_minimax_recapture_probability_ignores_attacker_path()
	test_simple_minimax_recapture_probability_en_passant()
	test_simple_minimax_opening_book_does_not_sleep_and_reports_honest_determinism()
	test_public_bots_same_seed_no_limit_match_move_for_move()
	test_setup_screen_removes_off_move_time_limit_and_defaults_to_250ms()
	test_bot_type_error_surfaces_after_one_call()
	test_bot_with_keyword_arguments_receives_deadline()
	test_white_win_on_ply_five_counts_three_full_moves()
	test_illegal_human_move_returns_a_message()
	test_seed_outside_signed_64_bit_is_rejected_before_the_match()
	test_cli_rejects_out_of_range_seed_with_exit_code_2()
	test_boundary_seeds_are_saved()
	test_setup_screen_seed_box_stops_at_18_digits()
	test_bot_turn_three_phases_match_base_seeded_matches()
	test_bot_turn_worker_thread_never_touches_live_board_or_sampler()
	test_a_prepared_turn_belongs_to_one_match_and_one_ply()
	test_bot_turn_refuses_stale_prepared_and_illegal_actions_without_mutating_match()
	test_bot_turn_exception_in_think_propagates_and_leaves_runner_usable()
	test_bot_turn_deadline_starts_at_think_not_prepare()
	test_undo_restores_the_records_summaries_and_repetition_counts()
	test_only_an_unfinished_two_human_match_can_be_undone()
	return True


if __name__ == "__main__":
	run_all_tests()
