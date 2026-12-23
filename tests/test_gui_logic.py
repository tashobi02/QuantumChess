"""Headless tests for the Pygame screens."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest


@pytest.fixture
def make_display():
	"""Return a function that opens a dummy window of a given size."""
	pygame.init()
	return lambda size=(1280, 720): pygame.display.set_mode(size)


def click(target, pos, button: int = 1):
	"""Send one mouse press at `pos` to a screen and return its answer."""
	event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=button, pos=tuple(pos))
	return target.handle_events([event])


# --- input ---
from backend.ai.actions import enumerate_legal_actions
from backend.ai.models import ActionKind
from backend.quantum.engine import QuantumChessEngine
from backend.replay_state import serialize_quantum_board
from backend.state import Color, Position
from frontend import pygame_app

A3, B1, C3 = (Position.from_algebraic(name) for name in ("a3", "b1", "c3"))


def _split_knight(engine) -> str:
	"""Split the b1 knight, inserting c3 before a3, and hand the turn back to White."""
	knight = engine.board.pieces_at(B1)[0][0].piece_id
	assert engine.split_move(knight, B1, C3, A3).success
	engine.board.turn = Color.WHITE
	return knight


def test_merge_listing_orders_sources_by_square_name() -> None:
	engine = QuantumChessEngine()
	_split_knight(engine)

	merges = [a for a in enumerate_legal_actions(engine) if a.action_kind == ActionKind.MERGE]

	assert merges
	assert all((a.source, a.secondary) == (A3, C3) for a in merges)


def test_merge_result_does_not_depend_on_source_order() -> None:
	boards = []
	for sources in ((A3, C3), (C3, A3)):
		engine = QuantumChessEngine()
		knight = _split_knight(engine)
		assert engine.merge_move(knight, *sources, B1).success
		boards.append(serialize_quantum_board(engine.board))
		boards[-1].pop("move_log")  # the log text repeats the argument order

	assert boards[0] == boards[1]


@pytest.mark.parametrize("sources", [(A3, C3), (C3, A3)])
def test_merge_clicks_in_either_order_give_the_listed_action(make_display, monkeypatch, sources) -> None:
	game = pygame_app.QuantumGameScreen(make_display(), pygame_app.AppSettings(sound_enabled=False))
	_split_knight(game.engine)
	listed = enumerate_legal_actions(game.engine)
	committed = []
	commit = game._commit_action
	monkeypatch.setattr(game, "_commit_action", lambda action: committed.append(action) or commit(action))
	game.mode = "merge"

	for square in (*sources, B1):
		half = game.square_size // 2
		click(game, (
			game.board_offset_x + square.col * game.square_size + half,
			game.board_offset_y + square.row * game.square_size + half,
		))

	assert len(committed) == 1 and committed[0] in listed
	assert [piece.piece_type.value for piece, _ in game.engine.board.pieces_at(B1)] == ["knight"]
	assert not game.engine.board.pieces_at(A3) and not game.engine.board.pieces_at(C3)


class _ReplayDb:
	def get_recent_games(self, limit=50):
		return []

	def get_game_by_id(self, game_id):
		return {"id": game_id, "total_moves": 4}

	def get_game_moves(self, game_id):
		moves = (("e2", "e4"), ("e7", "e5"), ("g1", "f3"), ("b8", "c6"))
		return [{"move_number": n, "from_pos": a, "to_pos": b} for n, (a, b) in enumerate(moves, start=1)]


def _build(name, surface, monkeypatch):
	"""Return (screen, send(events), observe()) for one screen with buttons."""
	settings = pygame_app.AppSettings(sound_enabled=False)
	if name == "victory":
		target = pygame_app.VictoryScreen(surface, Color.WHITE, "0:00")

		def send(events):
			answers = [target.handle_event(event) for event in events]
			return next((answer for answer in answers if answer), None)

		return target, send, dict
	if name == "menu":
		target = pygame_app.MainMenu(surface)
		return target, target.handle_events, dict
	if name == "settings":
		target = pygame_app.SettingsScreen(surface, settings)
		observe = lambda: {
			"sound": settings.sound_enabled,
			"board": target.board_index,
			"piece": target.piece_index,
		}
	elif name == "setup":
		target = pygame_app.GameSetupScreen(surface, settings)
		observe = lambda: {
			"white": target.white_index,
			"black": target.black_index,
			"seed_mode": target.seed_mode,
			"delay": target.delay_index,
			"limit": target.move_time_limit_index,
		}
	elif name == "records":
		monkeypatch.setattr(pygame_app, "get_database", lambda: _ReplayDb())
		target = pygame_app.PastRecordsScreen(surface)
		target.games = [{"id": 7}]
		target.selected_game_index = 0
		target.view_button.disabled = False
		observe = dict
	elif name == "replay":
		monkeypatch.setattr(pygame_app, "get_database", lambda: _ReplayDb())
		target = pygame_app.GameReplayScreen(surface, 1, settings)
		target.current_move_index = 2
		target._apply_moves_up_to_index()
		target._update_button_states()
		observe = lambda: {"move": target.current_move_index}
	else:
		target = pygame_app.GameScreen(surface, settings)
		undone = []
		monkeypatch.setattr(target.engine, "can_undo", lambda: True)
		monkeypatch.setattr(target.engine, "undo_move", lambda: undone.append(1))
		observe = lambda: {"undone": len(undone)}
	return target, target.handle_events, observe


def _step(key, delta, count=None):
	return lambda s, t: (None, {**s, key: (s[key] + delta) % count(t) if count else s[key] + delta})


def _answer(value):
	return lambda s, t: (value, s)


# One row per Button.is_clicked call site (the main menu's single site has four buttons).
BUTTON_CASES = [
	("victory", "new_game_button", _answer("new_game")),
	("victory", "menu_button", _answer("menu")),
	("menu", "new_game", _answer("new_game")),
	("menu", "past_records", _answer("past_records")),
	("menu", "settings", _answer("settings")),
	("menu", "quit", _answer("quit")),
	("settings", "back_button", _answer("menu")),
	("settings", "sound_button", lambda s, t: (None, {**s, "sound": not s["sound"]})),
	("settings", "board_prev_button", _step("board", -1, lambda t: len(t.available_boards))),
	("settings", "board_next_button", _step("board", 1, lambda t: len(t.available_boards))),
	("settings", "piece_prev_button", _step("piece", -1, lambda t: len(t.available_piece_sets))),
	("settings", "piece_next_button", _step("piece", 1, lambda t: len(t.available_piece_sets))),
	("setup", "back_button", _answer("menu")),
	("setup", "start_button", _answer(pygame_app.MatchConfig)),
	("setup", "white_button", _step("white", 1, lambda t: len(t.controller_options))),
	("setup", "black_button", _step("black", 1, lambda t: len(t.controller_options))),
	("setup", "seed_mode_button", lambda s, t: (None, {**s, "seed_mode": "manual"})),
	("setup", "delay_button", _step("delay", 1, lambda t: len(t.delay_options))),
	("setup", "move_time_limit_button", _step("limit", 1, lambda t: len(t.move_time_limit_options))),
	("records", "back_button", _answer("menu")),
	("records", "view_button", _answer("replay:7")),
	("replay", "back_button", _answer("past_records")),
	("replay", "first_button", lambda s, t: (None, {"move": 0})),
	("replay", "prev_button", _step("move", -1)),
	("replay", "next_button", _step("move", 1)),
	("replay", "last_button", lambda s, t: (None, {"move": 4})),
	("game", "undo_button", _step("undone", 1)),
]


@pytest.mark.parametrize("screen_name, button_name, outcome", BUTTON_CASES)
def test_button_acts_once_per_left_press(make_display, monkeypatch, screen_name, button_name, outcome) -> None:
	target, send, observe = _build(screen_name, make_display(), monkeypatch)
	button = target.buttons[button_name] if screen_name == "menu" else getattr(target, button_name)
	pos = button.rect.center
	press = lambda number: pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=number, pos=pos)
	# The pointer rests on the button with the left button held for the whole test.
	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: pos)
	monkeypatch.setattr(pygame.mouse, "get_pressed", lambda *a, **k: (True, False, False))
	before = observe()

	for events in ([], [pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1, 0, 0))]):
		assert send(events) is None
	for number in (2, 3, 4, 5):
		assert send([press(number)]) is None
	button.disabled = True
	assert send([press(1)]) is None
	assert observe() == before

	button.disabled = False
	expected_answer, expected_state = outcome(before, target)
	# The position comes from the event, not from where the pointer is now.
	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: (0, 0))
	answer = send([press(1)])
	if expected_answer is pygame_app.MatchConfig:
		assert isinstance(answer, pygame_app.MatchConfig)
	else:
		assert answer == expected_answer
	assert observe() == expected_state
	assert send([]) is None
	assert observe() == expected_state


def test_seed_box_accepts_only_ascii_digits(make_display) -> None:
	setup = pygame_app.GameSetupScreen(make_display(), pygame_app.AppSettings())
	setup.seed_mode = "manual"
	setup.seed_input_active = True

	setup.handle_events(
		[pygame.event.Event(pygame.KEYDOWN, key=pygame.K_2, unicode=char) for char in "²١x5"]
	)

	assert setup.seed_text == "5"
	assert setup._build_match_config().seed == 5


def test_fonts_do_not_come_from_a_home_folder() -> None:
	assert not [path for path in pygame_app.FONT_FILE_CANDIDATES if path.parts[1] == "home"]


def test_settings_survive_saving_and_loading(tmp_path) -> None:
	path = tmp_path / "data" / "settings.json"
	settings = pygame_app.AppSettings.load(path)
	assert settings == pygame_app.AppSettings()
	assert not path.exists()

	settings.board_name, settings.piece_set, settings.sound_enabled = "brown.png", "alpha", False
	settings.save()

	assert pygame_app.AppSettings.load(path) == settings


@pytest.mark.parametrize("content", [b"{not json", b"\xff\xfe\x00", b"[1, 2]", b""])
def test_corrupt_settings_file_loads_the_defaults(tmp_path, content) -> None:
	path = tmp_path / "settings.json"
	path.write_bytes(content)

	assert pygame_app.AppSettings.load(path) == pygame_app.AppSettings()


def test_invalid_settings_values_fall_back_one_by_one(tmp_path) -> None:
	path = tmp_path / "settings.json"
	path.write_text('{"board_name": "../nope.png", "piece_set": "alpha", "sound_enabled": "no", "extra": 1}')

	assert pygame_app.AppSettings.load(path) == pygame_app.AppSettings(piece_set="alpha")


def test_settings_that_cannot_be_written_do_not_crash(tmp_path) -> None:
	pygame_app.AppSettings.load(tmp_path).save()  # the path is a directory


def test_app_loads_the_settings_and_saves_a_change(make_display, monkeypatch, tmp_path) -> None:
	path = tmp_path / "settings.json"
	path.write_text('{"sound_enabled": false}')
	monkeypatch.setattr(pygame_app, "SETTINGS_PATH", path)
	surface = make_display()
	open_settings = pygame_app.MainMenu(surface).buttons["settings"].rect.center
	toggle_sound = pygame_app.SettingsScreen(surface, pygame_app.AppSettings()).sound_button.rect.center
	frames = iter(
		[[pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos)] for pos in (open_settings, toggle_sound)]
		+ [[pygame.event.Event(pygame.QUIT)]]
	)
	monkeypatch.setattr(pygame.event, "get", lambda *a, **k: next(frames))
	monkeypatch.setattr(pygame, "quit", lambda: None)  # cached fonts must outlive this test

	pygame_app.run_pygame_app()

	assert pygame_app.AppSettings.load(path).sound_enabled is True


# --- frames (W3.5) ---
from backend.state import Color, Position
from frontend.pygame_app import AppSettings, QuantumGameScreen, draw_panel


def _sq(name: str) -> Position:
    return Position(8 - int(name[1]), ord(name[0]) - ord("a"))


def _squares(names: str) -> set:
    return {_sq(name) for name in names.split()}


WHITE_START_SOURCES = _squares("a2 b2 c2 d2 e2 f2 g2 h2 b1 g1")
BLACK_START_SOURCES = _squares("a7 b7 c7 d7 e7 f7 g7 h7 b8 g8")


@pytest.fixture
def quantum_screen(make_display):
    make_display()
    return QuantumGameScreen(pygame.display.get_surface(), AppSettings(sound_enabled=False))


def _hints(screen) -> set:
    screen.draw()
    return screen._hint_source_squares()


def _press(screen, key: int) -> None:
    screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode="")])


def _apply(screen, source: str, *targets: str) -> None:
    """Play a regular move (one target) or a split (two targets) straight on the engine."""
    engine = screen.engine
    piece_id = engine.preferred_piece_on_square(_sq(source), color=engine.board.turn).piece_id
    action = engine.apply_regular_action if len(targets) == 1 else engine.split_move
    outcome = action(piece_id, _sq(source), *map(_sq, targets))
    assert outcome.success, outcome.message


def test_panel_surfaces_are_built_once_per_size_and_colour(make_display, monkeypatch):
    screen = make_display()
    rows = []
    real_line = pygame.draw.line
    monkeypatch.setattr(pygame.draw, "line", lambda *args: rows.append(args) or real_line(*args))
    rect = pygame.Rect(10, 10, 301, 203)  # a size no other test draws, so the cache starts cold

    draw_panel(screen, rect, fill_color=[10, 20, 30])
    assert len(rows) == rect.height
    draw_panel(screen, rect.move(5, 5), fill_color=(10, 20, 30), border_color=(1, 2, 3))
    assert len(rows) == rect.height
    draw_panel(screen, rect, fill_color=(11, 20, 30))
    assert len(rows) == 2 * rect.height


def test_move_hints_are_computed_once_while_nothing_changes(quantum_screen, monkeypatch):
    calls = []
    real = quantum_screen.engine.legal_regular_targets
    monkeypatch.setattr(
        quantum_screen.engine, "legal_regular_targets", lambda *args: calls.append(args) or real(*args)
    )

    quantum_screen.draw()
    first_frame = len(calls)
    quantum_screen.draw()

    assert first_frame > 0
    assert len(calls) == first_frame


def test_move_hints_refresh_after_a_move_an_undo_and_a_new_match(quantum_screen):
    assert _hints(quantum_screen) == WHITE_START_SOURCES

    quantum_screen._handle_board_click(_sq("e2"))
    quantum_screen._handle_board_click(_sq("e4"))
    assert _hints(quantum_screen) == BLACK_START_SOURCES

    _press(quantum_screen, pygame.K_u)
    assert _hints(quantum_screen) == WHITE_START_SOURCES

    # Undo and a different reply before the next frame: same move count, other position.
    _apply(quantum_screen, "e2", "e4")
    _apply(quantum_screen, "e7", "e5")
    assert _sq("e4") not in _hints(quantum_screen)
    _press(quantum_screen, pygame.K_u)
    _apply(quantum_screen, "d7", "d5")
    assert _sq("e4") in _hints(quantum_screen)

    new_match = QuantumGameScreen(quantum_screen.screen, quantum_screen.settings)
    assert _hints(new_match) == WHITE_START_SOURCES


def test_move_hints_refresh_after_a_mode_change(quantum_screen):
    _apply(quantum_screen, "b1", "a3", "c3")
    _apply(quantum_screen, "d7", "d5")
    assert _sq("e2") in _hints(quantum_screen)

    _press(quantum_screen, pygame.K_3)
    assert _hints(quantum_screen) == _squares("a3 c3")

    _press(quantum_screen, pygame.K_1)
    assert _sq("e2") in _hints(quantum_screen)


def test_move_hints_refresh_after_an_observation_collapses_a_piece(quantum_screen):
    _apply(quantum_screen, "b1", "a3", "c3")
    _apply(quantum_screen, "d7", "d5")
    _apply(quantum_screen, "h2", "h3")
    _apply(quantum_screen, "d5", "d4")
    _press(quantum_screen, pygame.K_3)
    assert _hints(quantum_screen) == _squares("a3 c3")

    # Certain branches are observed present, the half-probability knight on c3 absent.
    quantum_screen.engine.sampler.bernoulli = lambda probability: probability >= 1.0
    _apply(quantum_screen, "h3", "h4")
    _apply(quantum_screen, "d4", "c3")

    assert _hints(quantum_screen) == set()


def test_move_hints_follow_pause_replay_bot_turn_and_game_over(quantum_screen, monkeypatch):
    _apply(quantum_screen, "e2", "e4")
    _apply(quantum_screen, "e7", "e5")
    live = _hints(quantum_screen)
    assert live

    _press(quantum_screen, pygame.K_p)
    assert _hints(quantum_screen) == set()
    _press(quantum_screen, pygame.K_LEFT)
    assert _hints(quantum_screen) == set()
    _press(quantum_screen, pygame.K_p)
    assert _hints(quantum_screen) == live

    with monkeypatch.context() as patch:
        patch.setattr(quantum_screen, "_active_side_is_bot", lambda: True)
        assert _hints(quantum_screen) == set()
    assert _hints(quantum_screen) == live

    quantum_screen.engine.board.winner = Color.WHITE
    assert _hints(quantum_screen) == set()


# --- layout (W3.9, W3.9b) ---

import frontend.pygame_app as app
from backend import database

NOTICE = "Replay incomplete: stored moves end here"


class TextFont:
	"""Wrap a font and remember which text each rendered surface shows."""

	def __init__(self, font, rendered: dict):
		self._font = font
		self._rendered = rendered

	def render(self, text, *args):
		surface = self._font.render(text, *args)
		self._rendered[surface] = text
		return surface

	def __getattr__(self, name):
		return getattr(self._font, name)


@pytest.fixture
def rendered(monkeypatch):
	texts: dict = {}
	load_font = app.load_font
	monkeypatch.setattr(app, "load_font", lambda size: TextFont(load_font(size), texts))
	return texts


def stored_game(numbered_moves, total_moves: int = 0) -> int:
	"""Store a classical game with the given (move_number, from, to) rows."""
	db = database.get_database()
	game_id = db.start_game()
	for number, from_pos, to_pos in numbered_moves:
		color = "white" if number % 2 else "black"
		db.record_move(game_id, number, color, f"{from_pos}-{to_pos}", from_pos, to_pos, "pawn")
	if total_moves:
		db.complete_game(game_id, "white", "checkmate", total_moves, 1)
	return game_id


OPENING = [(1, "e2", "e4"), (2, "e7", "e5"), (3, "g1", "f3"), (4, "b8", "c6")]


@pytest.mark.parametrize("moves, total_moves, replayable", [
	(OPENING[:2] + OPENING[3:], 4, 2),  # move 3 is missing
	(OPENING[:2] + [(3, "a5", "a6")] + OPENING[3:], 4, 2),  # move 3 cannot be applied
	(OPENING[:3], 4, 3),  # the last move is missing
])
def test_replay_stops_at_the_first_missing_or_failing_move(make_display, rendered, moves, total_moves, replayable):
	screen = app.GameReplayScreen(make_display(), stored_game(moves, total_moves))
	assert screen.max_moves == replayable
	screen.draw()
	assert NOTICE not in rendered.values()

	screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_END)])
	screen.draw()

	assert screen.current_move_index == replayable
	assert NOTICE in rendered.values()
	assert "Final Position" not in rendered.values()


def test_replay_of_a_complete_game_shows_no_notice(make_display, rendered):
	screen = app.GameReplayScreen(make_display(), stored_game(OPENING, total_moves=4))
	screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_END)])
	screen.draw()

	assert screen.max_moves == 4
	assert "Final Position" in rendered.values()
	assert NOTICE not in rendered.values()


def test_replay_never_chooses_a_promotion_piece(make_display):
	to_last_rank = [(1, "a2", "a4"), (2, "h7", "h6"), (3, "a4", "a5"), (4, "h6", "h5"),
		(5, "a5", "a6"), (6, "h5", "h4"), (7, "a6", "b7"), (8, "h4", "h3"), (9, "b7", "a8")]
	screen = app.GameReplayScreen(make_display(), stored_game(to_last_rank))

	assert screen.max_moves == 8
