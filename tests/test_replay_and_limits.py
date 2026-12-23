"""Replay screens, the public bots' time limits and SplitMind guards, and the database viewer's listings."""

import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

from backend import database, db_viewer
from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.controllers import PUBLIC_BOT_KEYS, build_controller
from backend.ai.simple_minimax import _recapture_probability, _select_candidate_actions
from backend.ai.simulation import MatchConfig, SimulationRunner
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.replay_state import serialize_quantum_board
from backend.state import Color, PieceType, Position
from frontend import pygame_app


def _square(name: str) -> Position:
	return Position.from_algebraic(name)


@pytest.fixture
def surface():
	pygame.init()
	return pygame.display.set_mode((1280, 720))


def _press(screen, key: int):
	return screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=key)])


def _stored_game(moves) -> int:
	"""Store a completed classical game of (from, to) moves in the temporary database."""
	db = database.get_database()
	game_id = db.start_game("Ann", "Bob")
	for number, (source, target) in enumerate(moves, start=1):
		color = "white" if number % 2 else "black"
		db.record_move(game_id, number, color, f"{source}-{target}", source, target, "pawn")
	db.complete_game(game_id, "white", "checkmate", len(moves), 1)
	return game_id


# --- replay of a stored classical game ---


def _pieces(screen) -> dict[str, str]:
	return {
		piece.primary_position.to_algebraic(): f"{piece.color.value} {piece.piece_type.value}"
		for piece in screen.engine.board.pieces
		if piece.primary_position
	}


def test_replay_keys_show_the_position_after_each_stored_move(surface) -> None:
	game_id = _stored_game([("e2", "e4"), ("d7", "d5"), ("e4", "d5"), ("d8", "d5")])
	screen = pygame_app.GameReplayScreen(surface, game_id, pygame_app.AppSettings(sound_enabled=False))
	start = _pieces(screen)

	for _ in range(3):
		_press(screen, pygame.K_RIGHT)
	assert _pieces(screen)["d5"] == "white pawn" and len(_pieces(screen)) == 31
	assert (screen.last_move_from, screen.last_move_to) == (_square("e4"), _square("d5"))

	_press(screen, pygame.K_LEFT)  # the captured pawn comes back
	assert _pieces(screen)["d5"] == "black pawn" and _pieces(screen)["e4"] == "white pawn"
	assert len(_pieces(screen)) == 32

	_press(screen, pygame.K_END)
	_press(screen, pygame.K_RIGHT)  # nothing after the last move
	assert screen.current_move_index == 4
	assert _pieces(screen)["d5"] == "black queen" and "d8" not in _pieces(screen)

	_press(screen, pygame.K_HOME)
	_press(screen, pygame.K_LEFT)  # nothing before the first move
	assert screen.current_move_index == 0
	assert _pieces(screen) == start
	assert screen.last_move_from is None

	assert _press(screen, pygame.K_ESCAPE) == "past_records"


# --- replay inside a running match (P, Left, Right) ---


@pytest.mark.parametrize("black", ["human", "heuristic_v2"])
def test_in_match_replay_steps_back_and_resumes_the_same_position(surface, black) -> None:
	screen = pygame_app.QuantumGameScreen(
		surface,
		pygame_app.AppSettings(sound_enabled=False),
		MatchConfig(black_controller_key=black),
	)
	boards = [serialize_quantum_board(screen.engine.board)]
	for source, target in (("e2", "e4"), ("e7", "e5")):
		action = next(
			a for a in enumerate_legal_actions(screen.engine)
			if (a.source, a.target) == (_square(source), _square(target))
		)
		if screen.runner:
			screen.runner.apply_action(action)
		else:
			assert apply_action(screen.engine, action).success
		boards.append(serialize_quantum_board(screen.engine.board))
	start, after_white, live = boards

	def shown() -> dict:
		return serialize_quantum_board(screen.engine.board)

	_press(screen, pygame.K_p)
	assert screen.analysis_paused and shown() == live
	for key, expected in (
		(pygame.K_LEFT, after_white),
		(pygame.K_LEFT, start),
		(pygame.K_LEFT, start),
		(pygame.K_RIGHT, after_white),
	):
		_press(screen, key)
		assert shown() == expected

	_press(screen, pygame.K_p)
	assert not screen.analysis_paused and shown() == live


# --- time-limited games of the public bots ---

TIME_LIMIT_MS = 100
TOLERANCE_MS = 150


def _midgame() -> QuantumChessEngine:
	"""Move 4 with split pieces: past SplitMind's opening book, too big to search fully in the limit."""
	engine = QuantumChessEngine()
	for source, *targets in (
		("e2", "e4"), ("e7", "e5"), ("g1", "f3", "h3"), ("b8", "a6", "c6"), ("f1", "c4"), ("g8", "f6"),
	):
		piece_id = engine.board.pieces_at(_square(source))[0][0].piece_id
		move = engine.classical_move if len(targets) == 1 else engine.split_move
		assert move(piece_id, _square(source), *map(_square, targets)).success
	return engine


@pytest.mark.parametrize("key", PUBLIC_BOT_KEYS)
def test_time_limited_game_gets_every_legal_move_in_time(key) -> None:
	engine = _midgame()
	runner = SimulationRunner(
		MatchConfig(
			white_controller_key=key,
			black_controller_key=key,
			seed=1,
			max_full_moves=engine.board.move_number + 1,  # two moves each
			move_time_limit_ms=TIME_LIMIT_MS,
		),
		engine=engine,
	)

	while not runner.match_finished:
		legal = enumerate_legal_actions(engine)
		started = time.perf_counter()
		decision = runner.choose_action_for_current_turn()
		elapsed_ms = (time.perf_counter() - started) * 1000.0

		assert decision is not None and decision.action in legal
		assert decision.diagnostics["search_mode"] != "opening_book"
		assert elapsed_ms <= TIME_LIMIT_MS + TOLERANCE_MS
		runner.apply_chosen_decision(decision)

	assert runner.result.result_type in {"max_full_moves", "king_existence_zero"}
	assert runner.result.total_plies >= 2


# --- SplitMind guards ---


def _white_to_move(*pieces) -> QuantumChessEngine:
	"""A position past the opening book from (type, color, square or {square: probability})."""
	board = QuantumBoard()
	board.pieces = {}
	board.move_number = 6
	for number, (piece_type, color, squares) in enumerate(pieces):
		branches = squares if isinstance(squares, dict) else {squares: 1.0}
		branches = {_square(name): probability for name, probability in branches.items()}
		board.add_piece(
			piece_type, color, next(iter(branches)),
			piece_id=f"piece{number}", has_moved=True, branches=branches,
		)
	return QuantumChessEngine(board, seed=1)


def test_splitmind_out_of_time_still_finds_a_king_move_outside_its_candidates() -> None:
	# Ra1 attacks Kh1 and g3 guards h2, so Kg2 is the only move that saves the king.
	# The knights have enough moves to push Kg2 out of the candidate list.
	engine = _white_to_move(
		(PieceType.KING, Color.WHITE, "h1"),
		(PieceType.KNIGHT, Color.WHITE, "d5"),
		(PieceType.KNIGHT, Color.WHITE, "e5"),
		(PieceType.KING, Color.BLACK, "h8"),
		(PieceType.ROOK, Color.BLACK, "a1"),
		(PieceType.PAWN, Color.BLACK, "g3"),
	)
	actions = enumerate_legal_actions(engine)
	escape = next(a for a in actions if a.short_label() == "regular:h1->g2")
	assert escape not in _select_candidate_actions(engine, actions)
	bot = build_controller("simple_minimax_v1", Color.WHITE, seed=1, move_time_limit_ms=500)

	decision = bot.choose_action(engine, actions, deadline_at_monotonic=time.perf_counter())

	assert decision.diagnostics["used_fallback"] is True
	assert decision.action == escape


def test_splitmind_recapture_chance_counts_the_attackers_path_as_observed_empty() -> None:
	# Rd1xd5 only succeeds if Black's rook is not on d3, which doubles its chance of being on a5.
	engine = _white_to_move(
		(PieceType.KING, Color.WHITE, "h1"),
		(PieceType.ROOK, Color.WHITE, "d1"),
		(PieceType.KING, Color.BLACK, "h8"),
		(PieceType.PAWN, Color.BLACK, "d5"),
		(PieceType.ROOK, Color.BLACK, {"d3": 0.5, "a5": 0.25, "g7": 0.25}),
	)
	capture = next(a for a in enumerate_legal_actions(engine) if a.short_label() == "regular:d1xd5")

	assert _recapture_probability(engine, capture, Color.BLACK) == pytest.approx(0.5)


# --- database viewer with stored data ---


def test_viewer_lists_stored_games_and_saves(monkeypatch, capsys) -> None:
	game_id = _stored_game([("g1", "f3"), ("g8", "f6"), ("f3", "g1"), ("f6", "g8")] * 6)
	database.get_database().save_game_state("slot-1", {}, "black", 3, "Ann", "Bob", "midgame")

	def output(*args: str) -> str:
		monkeypatch.setattr(sys, "argv", ["db_viewer", *args])
		db_viewer.main()  # raises SystemExit on any error
		return capsys.readouterr().out

	games = output("games")
	assert f"Game #{game_id} - " in games
	assert "Ann (White) vs Bob (Black)\n  Winner: White by checkmate\n  Moves: 24 |" in games

	details = output("game", str(game_id))
	assert "Result: White wins by checkmate" in details
	assert "g1-f3" in details and "... and 4 more moves" in details

	assert any(line.split()[:4] == ["1", "Ann", "1", "1"] for line in output("leaderboard").splitlines())
	assert "slot-1\n  Ann (White) vs Bob (Black)\n  Current turn: Black | Moves: 3\n  midgame\n" in output("saved")
