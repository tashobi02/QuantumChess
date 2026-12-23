"""Headless tests for the Pygame screens."""

import os
from pathlib import Path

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
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend import replay_state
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

	def get_recent_quantum_matches(self, limit=50):
		return []

	def get_game_by_id(self, game_id):
		return {"id": game_id, "total_moves": 4}

	def get_game_moves(self, game_id):
		moves = (("e2", "e4"), ("e7", "e5"), ("g1", "f3"), ("b8", "c6"))
		return [{"move_number": n, "from_pos": a, "to_pos": b} for n, (a, b) in enumerate(moves, start=1)]


def _build(name, surface, monkeypatch):
	"""Return (screen, send(events), observe()) for one screen with buttons."""
	settings = pygame_app.AppSettings(sound_enabled=False)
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
		target = pygame_app.PastRecordsScreen(surface, view="classical")
		target.games = [{"id": 7}]
		target.selected_game_index = 0
		target.view_button.disabled = False
		observe = dict
	elif name == "qreplay":
		target = pygame_app.QuantumReplayScreen(surface, played_match(max_full_moves=2)[0], settings)
		for _ in range(2):
			target._step_analysis_cursor(1)
		observe = lambda: {"ply": target.analysis_cursor}
	elif name == "replay":
		monkeypatch.setattr(pygame_app, "get_database", lambda: _ReplayDb())
		target = pygame_app.GameReplayScreen(surface, 1, settings)
		target.current_move_index = 2
		target._apply_moves_up_to_index()
		target._update_button_states()
		observe = lambda: {"move": target.current_move_index}
	else:
		raise ValueError(name)
	return target, target.handle_events, observe


def _step(key, delta, count=None):
	return lambda s, t: (None, {**s, key: (s[key] + delta) % count(t) if count else s[key] + delta})


def _answer(value):
	return lambda s, t: (value, s)


# One row per Button.is_clicked call site (the main menu's single site has four buttons).
BUTTON_CASES = [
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
	("qreplay", "back", _answer("past_records")),
	("qreplay", "prev", _step("ply", -1)),
	("qreplay", "next", _step("ply", 1)),
]


@pytest.mark.parametrize("screen_name, button_name, outcome", BUTTON_CASES)
def test_button_acts_once_per_left_press(make_display, monkeypatch, screen_name, button_name, outcome) -> None:
	target, send, observe = _build(screen_name, make_display(), monkeypatch)
	named = {"menu": "buttons", "qreplay": "mode_buttons"}.get(screen_name)
	button = getattr(target, named)[button_name] if named else getattr(target, button_name)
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


@pytest.mark.parametrize("module, name", [
	(pygame_app, "GameScreen"),
	(pygame_app, "PromotionDialog"),
	(pygame_app, "VictoryScreen"),
	(replay_state, "serialize_classical_board"),
	(replay_state, "deserialize_classical_board"),
])
def test_classical_play_screens_are_retired(module, name) -> None:
	assert not hasattr(module, name)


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


SIZES = [(1280, 720), (1024, 768), (800, 600), (1920, 1080)]
at_every_size = pytest.mark.parametrize("size", SIZES, ids=lambda size: f"{size[0]}x{size[1]}")
created_or_resized = pytest.mark.parametrize("resized", [False, True], ids=["created", "resized"])


class Recorder(pygame.Surface):
	"""A window-sized surface that remembers where everything was blitted."""

	def __init__(self, size):
		super().__init__(size)
		self.blitted = []

	def blit(self, source, dest, *args, **kwargs):
		self.blitted.append((source, pygame.Rect((dest[0], dest[1]), source.get_size())))
		return super().blit(source, dest, *args, **kwargs)


@pytest.fixture
def panels(monkeypatch):
	drawn: list = []
	draw_panel = app.draw_panel

	def record(screen, rect, *args, **kwargs):
		drawn.append(pygame.Rect(rect))
		draw_panel(screen, rect, *args, **kwargs)

	monkeypatch.setattr(app, "draw_panel", record)
	return drawn


def open_at(make_display, size, resized: bool, factory):
	"""Create a screen at `size`, or create it at another size and resize it."""
	first = ((800, 600) if size != (800, 600) else (1280, 720)) if resized else size
	make_display(first)
	screen = factory(Recorder(first))
	if resized:
		make_display(size)
		screen.resize(Recorder(size))
	return screen


def draw_frame(screen, rendered, panels):
	screen.screen.blitted.clear()
	panels.clear()
	screen.draw()
	return [(rendered[source], rect) for source, rect in screen.screen.blitted if source in rendered]


def buttons_of(screen):
	found = [value for value in vars(screen).values() if isinstance(value, app.Button)]
	return found + list(getattr(screen, "mode_buttons", {}).values())


def assert_layout(screen, rendered, panels, *, buttons_in_panels: bool = False):
	"""Everything lies in the window and nothing covers anything else."""
	texts = draw_frame(screen, rendered, panels)
	window = screen.screen.get_rect()
	buttons = buttons_of(screen)

	def apart_or_inside(inner, outer):
		return outer.contains(inner) or not outer.colliderect(inner)

	for text, rect in texts:
		assert window.contains(rect), (text, rect)
	for button in buttons:
		assert window.contains(button.rect), (button.text, button.rect)
	for panel in panels:
		assert window.contains(panel), panel
	for index, (text, rect) in enumerate(texts):
		for other_text, other in texts[index + 1:]:
			assert not rect.colliderect(other), (text, rect, other_text, other)
		for button in buttons:
			own_label = text == button.text and button.rect.contains(rect)
			assert own_label or not button.rect.colliderect(rect), (text, rect, button.text, button.rect)
		for panel in panels:
			assert apart_or_inside(rect, panel), (text, rect, panel)
	for index, button in enumerate(buttons):
		for other in buttons[index + 1:]:
			assert not button.rect.colliderect(other.rect), (button.text, other.text)
		for panel in panels:
			allowed = apart_or_inside(button.rect, panel) if buttons_in_panels else not panel.colliderect(button.rect)
			assert allowed, (button.text, button.rect, panel)
	for index, panel in enumerate(panels):
		for other in panels[index + 1:]:
			assert not panel.colliderect(other) or panel.contains(other) or other.contains(panel), (panel, other)
	return [text for text, _ in texts]


KNIGHT_SHUFFLE = [("g1", "f3"), ("g8", "f6"), ("f3", "g1"), ("f6", "g8")]
LONG_GAME = [(number, *KNIGHT_SHUFFLE[(number - 1) % 4]) for number in range(1, 41)]


@at_every_size
@created_or_resized
def test_replay_screen_fits_the_window(make_display, rendered, panels, size, resized):
	game_id = stored_game(LONG_GAME, total_moves=41)
	screen = open_at(make_display, size, resized, lambda surface: app.GameReplayScreen(
		surface, game_id, app.AppSettings(sound_enabled=False)))

	texts = assert_layout(screen, rendered, panels)
	assert "Starting Position" in texts
	assert screen.board_size >= 240
	pieces = [1 for source, _ in screen.screen.blitted
		if source not in rendered and source.get_size() == (screen.square_size, screen.square_size)]
	assert len(pieces) == 32

	screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_END)])
	texts = assert_layout(screen, rendered, panels)
	assert NOTICE in texts
	assert "Move 40 / 40" in texts
	assert any(text.startswith("40. Black") for text in texts)  # the move list scrolled


@at_every_size
def test_replay_next_button_advances_one_move_at_its_place(make_display, monkeypatch, size):
	game_id = stored_game(OPENING, total_moves=4)
	screen = open_at(make_display, size, True, lambda surface: app.GameReplayScreen(
		surface, game_id, app.AppSettings(sound_enabled=False)))
	center = screen.next_button.rect.center
	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: center)
	monkeypatch.setattr(pygame.mouse, "get_pressed", lambda *args: (True, False, False))

	click(screen, center)

	assert screen.current_move_index == 1


def test_replay_clips_long_player_names(make_display, rendered, panels):
	db = database.get_database()
	game_id = db.start_game("W" * 60, "B" * 60)
	screen = open_at(make_display, (800, 600), False, lambda surface: app.GameReplayScreen(
		surface, game_id, app.AppSettings(sound_enabled=False)))

	assert_layout(screen, rendered, panels)


@at_every_size
@created_or_resized
def test_setup_screen_fits_the_window(make_display, rendered, panels, size, resized):
	screen = open_at(make_display, size, resized, lambda surface: app.GameSetupScreen(surface, app.AppSettings()))

	assert_layout(screen, rendered, panels, buttons_in_panels=True)
	screen.seed_mode = "manual"
	screen.seed_input_active = True
	screen.seed_text = "9" * 18
	screen.status_message = "Enter a numeric seed or switch seed mode back to Auto."
	screen._refresh_labels()
	assert_layout(screen, rendered, panels, buttons_in_panels=True)

	assert screen.screen.get_rect().contains(screen.seed_input_rect)
	for button in buttons_of(screen):
		assert not button.rect.colliderect(screen.seed_input_rect), button.text


def match_screen(surface, white: str = "human", black: str = "random_v1", **config):
	return app.QuantumGameScreen(surface, app.AppSettings(sound_enabled=False),
		app.MatchConfig(white, black, seed=1, **config))


@at_every_size
@created_or_resized
def test_match_screen_fits_the_window(make_display, rendered, panels, size, resized):
	screen = open_at(make_display, size, resized, match_screen)

	for mode in ("regular", "split", "merge"):
		screen._set_mode(mode)
		assert_layout(screen, rendered, panels)

	screen.engine.board.move_log = ["a long move description " * 4] * 40
	screen.event_lines = ["a long event description " * 6] * 5
	screen.status_message = "a long status message " * 12
	screen.analysis_paused = True
	screen.analysis_snapshots = [screen.initial_board_state] * 2
	assert_layout(screen, rendered, panels)


@at_every_size
def test_match_screen_without_a_bot_and_with_long_names_fits(make_display, rendered, panels, size):
	two_humans = open_at(make_display, size, False, lambda surface: match_screen(surface, black="human"))
	assert_layout(two_humans, rendered, panels)

	long_names = open_at(make_display, size, False, lambda surface: match_screen(surface, white_name="W" * 80))
	assert_layout(long_names, rendered, panels)


@at_every_size
def test_game_over_dialog_stays_in_the_window(make_display, rendered, size):
	screen = open_at(make_display, size, False, lambda surface: match_screen(surface, white_name="W" * 80))
	screen._commit_action(screen.runner.available_actions()[0])
	screen._end_current_match()
	screen.runner.result.winner = app.Color.WHITE
	screen.screen.blitted.clear()

	screen._draw_winner_popup()

	texts = [(rendered[source], rect) for source, rect in screen.screen.blitted if source in rendered]
	assert any("won by" in text for text, _ in texts)
	for text, rect in texts:
		assert screen.screen.get_rect().contains(rect), (text, rect)


@created_or_resized
def test_match_and_setup_boards_and_panels_keep_their_place_at_1280x720(make_display, resized):
	match = open_at(make_display, (1280, 720), resized, match_screen)
	setup = open_at(make_display, (1280, 720), resized,
		lambda surface: app.GameSetupScreen(surface, app.AppSettings()))

	assert (match.board_offset_x, match.board_offset_y, match.board_size) == (347, 88, 536)
	assert match._left_panel_rect() == pygame.Rect(79, 88, 240, 536)
	assert match._right_panel_rect() == pygame.Rect(911, 88, 290, 536)
	assert match.undo_button.rect == pygame.Rect(1019, match.undo_button.rect.y, 170, match.undo_button.rect.height)
	assert setup.content_rect == pygame.Rect(260, 120, 760, 540)

# --- bot thread (W3.6) ---
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace

from backend.ai.models import AgentIdentity, BotDecision


class _GatedBot:
	"""A bot whose search lasts until the test releases it."""

	def __init__(self, choose=None, error=None):
		self.agent_identity = AgentIdentity("Gated Bot", "bot", "gated")
		self.choose = choose or (lambda actions: actions[0])
		self.error = error
		self.release = threading.Event()
		self.started = threading.Event()
		self.thread = None
		self.calls = 0

	def choose_action(self, engine, legal_actions):
		self.calls += 1
		self.thread = threading.current_thread()
		enumerate_legal_actions(engine)  # search the engine it was given, as real bots do
		self.started.set()
		assert self.release.wait(5), "the screen waited for the search"
		if self.error:
			raise self.error
		self.chosen = self.choose(legal_actions)
		return BotDecision(self.chosen, 0.0, len(legal_actions), 1.0)

	def finish(self) -> None:
		"""Let the search end and wait until its thread is gone."""
		self.release.set()
		assert self.thread is not threading.main_thread()
		self.thread.join(5)
		assert not self.thread.is_alive()


@pytest.fixture
def gated_bot():
	bots = []

	def make(**kwargs):
		bots.append(_GatedBot(**kwargs))
		return bots[-1]

	yield make
	for bot in bots:  # never leave a search running after a test
		bot.release.set()
		if bot.thread not in (None, threading.main_thread()):
			bot.thread.join(5)


def bot_match(make_display, bot, color: str = "black"):
	"""Open a match of a human against `bot`, which plays `color`."""
	keys = {"white": "human", "black": "human", color: "random_v1"}
	screen = match_screen(make_display(), **keys)
	setattr(screen.runner, f"{color}_controller", bot)
	return screen


def start_search(screen, bot) -> None:
	screen.handle_events([])
	assert bot.started.wait(5)


def white_opens(screen, bot) -> None:
	"""Play one human move and let the black bot start thinking."""
	screen._commit_action(screen.runner.available_actions()[0])
	start_search(screen, bot)


def run_frames(screen, count: int = 3) -> None:
	for _ in range(count):
		assert screen.handle_events([]) is None
		screen.draw()


def press_key(screen, key: int):
	return screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=key)])


def stored_matches() -> list:
	"""Return (result_type, total_plies) of every stored quantum match."""
	with closing(sqlite3.connect(database.get_database().db_path)) as connection:
		return connection.execute("SELECT result_type, total_plies FROM quantum_matches").fetchall()


def test_the_screen_keeps_running_while_a_bot_thinks(make_display, monkeypatch, gated_bot):
	bot = gated_bot()
	screen = bot_match(make_display, bot)
	white_opens(screen, bot)
	listed, listing = [], screen.runner.available_actions
	monkeypatch.setattr(screen.runner, "available_actions", lambda **kwargs: listed.append(1) or listing(**kwargs))

	run_frames(screen, 10)

	assert bot.thread is not threading.main_thread()
	assert len(screen.runner.action_records) == 1 and bot.calls == 1
	assert "thinking" in screen.status_message
	assert not listed  # listing every legal move in each frame would starve the search

	screen.next_bot_turn_at_ms = pygame.time.get_ticks() + 60_000
	bot.finish()
	run_frames(screen)
	assert len(screen.runner.action_records) == 1  # the bot delay still holds the move back
	screen.next_bot_turn_at_ms = 0
	run_frames(screen)
	assert [record.action for record in screen.runner.action_records][1:] == [bot.chosen]
	assert bot.calls == 1
	assert screen.undo_button.disabled and screen.engine.can_undo()  # only two humans may undo


def test_the_search_thread_never_touches_the_live_board(make_display, gated_bot):
	bot = gated_bot()
	screen = bot_match(make_display, bot, "white")
	live, users = screen.engine.board, set()

	class Watched(type(live)):
		def __getattribute__(self, name):
			if self is live:
				users.add(threading.current_thread())
			return super().__getattribute__(name)

	live.__class__ = Watched
	start_search(screen, bot)
	run_frames(screen)
	bot.finish()
	run_frames(screen)

	assert len(screen.runner.action_records) == 1
	assert users == {threading.main_thread()}


@pytest.mark.parametrize("leave", ["escape", "end_key", "end_button"])
def test_leaving_a_match_does_not_wait_and_drops_the_result(make_display, gated_bot, leave):
	bot = gated_bot()
	screen = bot_match(make_display, bot)
	white_opens(screen, bot)

	if leave == "escape":
		assert press_key(screen, pygame.K_ESCAPE) == "menu"
		screen.finalize_before_exit()  # what the app loop does next, and on window close
	elif leave == "end_key":
		press_key(screen, pygame.K_e)
	else:
		click(screen, screen.end_match_button.rect.center)

	assert stored_matches() == [("aborted", 1)]  # stored while the search still runs
	bot.finish()
	run_frames(screen)
	screen.finalize_before_exit()

	assert len(screen.runner.action_records) == 1
	assert stored_matches() == [("aborted", 1)]


def test_a_new_match_waits_for_the_old_search_and_never_gets_its_result(make_display, gated_bot):
	old_bot, new_bot = gated_bot(), gated_bot(choose=lambda actions: actions[-1])
	old = bot_match(make_display, old_bot, "white")
	start_search(old, old_bot)
	old.finalize_before_exit()

	new = bot_match(make_display, new_bot, "white")
	run_frames(new)
	assert not new_bot.started.wait(0.2)  # one search at a time

	old_bot.finish()
	start_search(new, new_bot)
	assert not new.runner.action_records
	new_bot.finish()
	run_frames(new)

	assert [record.action for record in new.runner.action_records] == [new_bot.chosen]
	assert not old.runner.action_records and not stored_matches()


@pytest.mark.parametrize("finishes_while_paused", [True, False])
def test_pausing_keeps_the_search_and_applies_it_once_after_resuming(make_display, gated_bot, finishes_while_paused):
	bot = gated_bot()
	screen = bot_match(make_display, bot)
	white_opens(screen, bot)
	live = serialize_quantum_board(screen.engine.board)

	press_key(screen, pygame.K_p)
	press_key(screen, pygame.K_LEFT)
	if finishes_while_paused:
		bot.finish()
	run_frames(screen)
	assert screen.analysis_paused and len(screen.runner.action_records) == 1
	press_key(screen, pygame.K_p)
	assert serialize_quantum_board(screen.engine.board) == live  # move log and move number included
	if not finishes_while_paused:
		run_frames(screen)
		bot.finish()
	run_frames(screen, 5)

	assert [record.action for record in screen.runner.action_records][1:] == [bot.chosen]
	assert bot.calls == 1


@pytest.mark.parametrize("color, moves", [("white", 0), ("black", 1)])
def test_a_failing_search_aborts_the_match_with_a_message(make_display, gated_bot, color, moves):
	bot = gated_bot(error=RuntimeError("search broke"))
	screen = bot_match(make_display, bot, color)
	white_opens(screen, bot) if moves else start_search(screen, bot)

	bot.finish()
	run_frames(screen)

	assert screen.runner.result.result_type == "aborted"
	assert "search broke" in screen.status_message
	assert screen._winner_popup_message() == "Match aborted: the bot failed"  # the status bar is dimmed behind it
	screen.finalize_before_exit()
	assert stored_matches() == [("aborted", 1)] * moves  # a match without a move is not stored
	assert bot.calls == 1


def test_an_illegal_bot_action_loses_the_match_as_in_the_cli(make_display, gated_bot):
	bot = gated_bot(choose=lambda actions: replace(actions[0], piece_id="no_such_piece"))
	screen = bot_match(make_display, bot)
	white_opens(screen, bot)

	bot.finish()
	run_frames(screen)

	assert (screen.runner.result.result_type, screen.runner.result.winner) == ("illegal_action", Color.WHITE)
	assert stored_matches() == [("illegal_action", 1)]
	assert bot.calls == 1


@pytest.mark.parametrize("kind", ["move", "error", "illegal move"])
def test_a_result_for_another_position_is_dropped_and_searched_again(make_display, gated_bot, kind):
	bot = gated_bot(**{
		"move": {},
		"error": {"error": RuntimeError("broken bot")},
		"illegal move": {"choose": lambda actions: replace(actions[0], piece_id="missing")},
	}[kind])
	screen = bot_match(make_display, bot)
	white_opens(screen, bot)
	pawn = screen.engine.board.pieces_at(Position.from_algebraic("h7"))[0][0]
	screen.engine.board.remove_piece(pawn.piece_id)

	bot.finish()
	bot.release.clear()  # hold the second search
	bot.started.clear()
	run_frames(screen)

	assert bot.started.wait(5) and bot.calls == 2
	assert len(screen.runner.action_records) == 1 and not screen.runner.match_finished
	assert "thinking" in screen.status_message


@pytest.fixture
def clock(monkeypatch):
	"""Replace pygame's millisecond clock with one that only the test moves."""
	now = {"ms": 1000}
	monkeypatch.setattr(pygame.time, "get_ticks", lambda: now["ms"])
	return now


@pytest.fixture
def searching(make_display, monkeypatch, gated_bot, clock):
	"""A match drawn once while its black bot searches, and the moves each later real draw showed."""
	bot = gated_bot()
	screen = bot_match(make_display, bot)
	drawn, paint = [], app.draw_app_background  # every real draw starts with the background
	monkeypatch.setattr(app, "draw_app_background",
		lambda surface: drawn.append(len(screen.engine.board.move_log)) or paint(surface))
	white_opens(screen, bot)
	screen.draw()
	return screen, bot, drawn


def quiet_frames(screen, count: int = 1) -> None:
	for _ in range(count):
		screen.handle_events([])
		screen.draw()


def test_a_quiet_screen_is_redrawn_less_often_while_a_bot_searches(searching, clock):
	screen, _, drawn = searching

	quiet_frames(screen, 5)
	clock["ms"] += app.BOT_SEARCH_REDRAW_MS - 1
	quiet_frames(screen)
	assert drawn == [1]

	clock["ms"] += 1
	quiet_frames(screen, 5)
	assert drawn == [1, 1]


@pytest.mark.parametrize("change", ["mouse", "key", "resize"])
def test_input_and_resize_redraw_at_once_during_a_search(searching, make_display, change):
	screen, _, drawn = searching

	if change == "mouse":
		screen.handle_events([pygame.event.Event(pygame.MOUSEMOTION, pos=(5, 5), rel=(1, 1), buttons=(0, 0, 0))])
	elif change == "key":
		press_key(screen, pygame.K_a)  # a key that changes nothing
	else:
		screen.resize(make_display((800, 600)))
	screen.draw()
	assert drawn == [1, 1]

	quiet_frames(screen, 3)
	assert drawn == [1, 1]


def test_the_next_draw_after_a_search_is_real(searching, clock):
	screen, bot, drawn = searching
	screen.next_bot_turn_at_ms = clock["ms"] + 1000
	quiet_frames(screen)
	assert drawn == [1]

	bot.finish()
	quiet_frames(screen)
	assert drawn == [1, 1]  # the search is over, although the bot delay still holds its move

	screen.next_bot_turn_at_ms = clock["ms"]
	quiet_frames(screen)
	assert drawn == [1, 1, 2]  # the new position, without waiting for the clock


def test_pause_resume_and_the_returning_thinking_message_redraw_at_once(searching):
	screen, _, drawn = searching

	press_key(screen, pygame.K_p)
	screen.draw()
	assert len(drawn) == 2 and "paused" in screen.status_message

	press_key(screen, pygame.K_p)
	screen.draw()
	assert len(drawn) == 3 and "Resumed" in screen.status_message

	quiet_frames(screen)  # no input, but "is thinking" replaces "Resumed"
	assert len(drawn) == 4 and "thinking" in screen.status_message
	quiet_frames(screen, 3)
	assert len(drawn) == 4


def test_ending_a_match_during_a_search_draws_the_result_popup(searching, monkeypatch):
	screen, _, drawn = searching
	popups, popup = [], screen._draw_winner_popup
	monkeypatch.setattr(screen, "_draw_winner_popup",
		lambda: popups.append(screen._winner_popup_message()) or popup())

	click(screen, screen.end_match_button.rect.center)
	screen.draw()

	assert len(drawn) == 2 and popups == ["Draw by aborted"]

# --- two-human matches are recorded (W3.7) ---
import json

from backend.ai import MatchConfig, SimulationRunner, simulation
from backend.state import PieceType

KNIGHT_SHUFFLE = ("regular:g1->f3", "regular:g8->f6", "regular:f3->g1", "regular:f6->g8")


def two_humans(make_display, seed: int = 1):
	return app.QuantumGameScreen(make_display(), app.AppSettings(sound_enabled=False), MatchConfig(seed=seed))


def listed_action(engine, label: str):
	return next(action for action in enumerate_legal_actions(engine) if action.short_label() == label)


def play(screen, *labels) -> None:
	for label in labels:
		screen._commit_action(listed_action(screen.engine, label))
		screen.handle_events([])  # the next frame, where a position without a move is noticed


def stored_plies() -> list:
	with closing(sqlite3.connect(database.get_database().db_path)) as connection:
		return connection.execute(
			"SELECT notation, board_state_json FROM quantum_match_actions ORDER BY ply_number").fetchall()


def test_undone_moves_leave_nothing_in_a_stored_two_human_match(make_display):
	screen = two_humans(make_display)
	play(screen, *KNIGHT_SHUFFLE, *KNIGHT_SHUFFLE)  # ply 8: this position for the second time
	press_key(screen, pygame.K_u)
	play(screen, KNIGHT_SHUFFLE[3])  # still the second time, not the third
	assert not screen.runner.match_finished
	click(screen, screen.undo_button.rect.center)
	press_key(screen, pygame.K_z)
	play(screen, "split:b1->a3|c3")  # a different move, taken back again
	press_key(screen, pygame.K_u)
	play(screen, *KNIGHT_SHUFFLE[2:], KNIGHT_SHUFFLE[0])
	assert not screen.runner.match_finished
	play(screen, KNIGHT_SHUFFLE[1])  # both knights out for the third time, after plies 2 and 6

	straight = SimulationRunner(MatchConfig(seed=1))  # the same game without any undo
	for label in (KNIGHT_SHUFFLE * 3)[:10]:
		straight.apply_action(listed_action(straight.engine, label))

	assert straight.result.result_type == "threefold_repetition"
	assert stored_matches() == [("threefold_repetition", 10)]
	assert stored_plies() == [(record.notation, json.dumps(record.board_state)) for record in straight.action_records]
	assert screen.runner.result.white_summary == straight.result.white_summary
	assert screen.runner.result.black_summary == straight.result.black_summary


def test_a_two_human_match_ends_when_the_next_player_has_no_move(make_display):
	screen = two_humans(make_display)
	board = screen.engine.board
	board.pieces.clear()
	for kind, color, square in (
		(PieceType.KING, Color.WHITE, "e1"), (PieceType.PAWN, Color.WHITE, "a4"), (PieceType.PAWN, Color.BLACK, "a5"),
	):
		board.add_piece(kind, color, Position.from_algebraic(square), has_moved=True)

	play(screen, "regular:e1->e2")

	assert screen.runner.result.result_type == "no_legal_action"
	assert stored_matches() == [("no_legal_action", 1)]

	assert "no legal action" in screen._winner_popup_message()
	press_key(screen, pygame.K_p)
	assert screen.analysis_paused and screen._winner_popup_message() is None  # it would hide the reviewed board
	press_key(screen, pygame.K_p)
	assert "no legal action" in screen._winner_popup_message()
	assert press_key(screen, pygame.K_n) == "new_game"


def test_the_manual_seed_decides_the_observations_of_a_two_human_match(make_display):
	def capture_a_split_knight(seed: int):
		screen = two_humans(make_display, seed)
		play(screen, "regular:e2->e4", "split:b8->a6|c6", "regular:f1xa6")
		record = screen.runner.action_records[-1]
		return record.capture_succeeded, record.events

	first = [capture_a_split_knight(seed) for seed in range(12)]

	assert first == [capture_a_split_knight(seed) for seed in range(12)]
	assert {succeeded for succeeded, _ in first} == {True, False}


@pytest.mark.parametrize("leave", ["end_key", "end_button", "exit"])
def test_a_two_human_match_is_stored_as_aborted_only_if_a_move_stands(make_display, leave):
	screen = two_humans(make_display)

	def end() -> None:
		if leave == "end_key":
			press_key(screen, pygame.K_e)
		elif leave == "end_button":
			click(screen, screen.end_match_button.rect.center)
		else:
			screen.finalize_before_exit()

	end()  # no move yet
	play(screen, "regular:e2->e4")
	press_key(screen, pygame.K_u)
	end()  # every move taken back
	assert stored_matches() == [] and not screen.runner.match_finished

	play(screen, "regular:d2->d4")
	end()
	end()
	press_key(screen, pygame.K_u)  # a stored match stays as it is

	assert stored_matches() == [("aborted", 1)]
	assert len(screen.runner.action_records) == len(screen.engine.board.move_log) == 1


@pytest.mark.parametrize("seed, captured", [(1, False), (2, True)])  # the knight branch is absent or removed
def test_undo_restores_the_position_after_a_capture_and_a_replay_pause(make_display, seed, captured):
	screen = two_humans(make_display, seed)
	play(screen, "regular:e2->e4", "split:b8->a6|c6")
	before = serialize_quantum_board(screen.engine.board)
	play(screen, "regular:f1xa6")
	assert screen.runner.action_records[-1].capture_succeeded is captured
	after_capture = serialize_quantum_board(screen.engine.board)

	for key in (pygame.K_p, pygame.K_LEFT, pygame.K_LEFT):
		press_key(screen, key)
	assert screen.analysis_paused and screen.analysis_cursor == 1
	press_key(screen, pygame.K_u)  # no undo while replaying
	press_key(screen, pygame.K_p)
	assert serialize_quantum_board(screen.engine.board) == after_capture
	press_key(screen, pygame.K_u)

	assert serialize_quantum_board(screen.engine.board) == before
	assert screen.runner.action_records[-1].board_state == before
	assert screen.runner.summary_for(Color.WHITE).capture_attempts == 0


def test_a_quiet_two_human_frame_stops_listing_moves_at_the_first_one(make_display, monkeypatch):
	screen = two_humans(make_display)
	play(screen, "regular:e2->e4")
	asked, listing = [], simulation.enumerate_legal_actions
	monkeypatch.setattr(simulation, "enumerate_legal_actions",
		lambda engine, **kwargs: asked.append(kwargs.get("max_actions")) or listing(engine, **kwargs))

	run_frames(screen, 5)

	assert asked == [1] * 5


# --- past records (W5.3) ---

from types import SimpleNamespace

HUMAN = ("Player 1", "human", "")
RANDOM = ("Random Bot", "bot", "v1")
TIMED = ("Heuristic Bot v2", "bot", "v3/250ms")


def stored_match(white=TIMED, black=RANDOM, winner=None, result_type="max_full_moves", plies=8,
		end_time="2026-04-15T18:14:14.987038") -> int:
	"""Store one quantum match row for two (name, kind, version) agents."""
	db = database.get_database()
	with db._get_connection() as conn:
		cursor = conn.cursor()
		ids = [db._ensure_agent(cursor, SimpleNamespace(name=name, kind=kind, version=version))
			for name, kind, version in (white, black)]
		cursor.execute(
			"INSERT INTO quantum_matches (start_time, end_time, duration_seconds, seed, mode, white_agent_id,"
			" black_agent_id, winner, result_type, full_moves, total_plies, final_board_state)"
			" VALUES (?, ?, 0, 1, 'bot_vs_bot', ?, ?, ?, ?, ?, ?, '{}')",
			(end_time, end_time, *ids, winner, result_type, (plies + 1) // 2, plies),
		)
		return cursor.lastrowid


def press(screen, key: int):
	return screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=key)])


def first_row_pos(screen) -> tuple[int, int]:
	return (screen.list_panel_x + 50, screen.list_panel_y + 70)


def record_rows(screen, rendered, panels) -> list[list[str]]:
	"""The texts drawn inside each fully visible list row, top row first."""
	top = screen.list_panel_y + 60
	rows: dict = {}
	for text, rect in draw_frame(screen, rendered, panels):
		if rect.y >= top and rect.bottom <= screen.list_panel_y + screen.list_panel_height:
			rows.setdefault((rect.y - top) // screen.row_height, []).append(text)
	return [sorted(rows[index]) for index in sorted(rows)]


def test_records_screen_lists_stored_quantum_matches_newest_first(make_display, rendered, panels):
	# Stored out of date order, with an old-style version that carries no time limit.
	old_bot = ("Heuristic Bot", "bot", "v1")
	self_play = stored_match(old_bot, old_bot, plies=4)
	aborted = stored_match(HUMAN, TIMED, result_type="aborted", plies=10, end_time="2026-10-07T12:07:50.897022")
	won = stored_match(TIMED, RANDOM, "black", "king_existence_zero", 28, "2026-05-01T09:05:00")
	screen = open_at(make_display, (1280, 720), False, app.PastRecordsScreen)

	assert record_rows(screen, rendered, panels) == [sorted(row) for row in (
		[f"#{aborted}", "Player 1", "vs Heuristic Bot v2 (v3/250ms)", "Aborted", "not finished",
			"10", "2026-10-07", "12:07"],
		[f"#{won}", "Heuristic Bot v2 (v3/250ms)", "vs Random Bot (v1)", "Black wins", "king captured",
			"28", "2026-05-01", "09:05"],
		[f"#{self_play}", "Heuristic Bot (v1)", "Self-play (both sides)", "Draw", "move limit",
			"4", "2026-04-15", "18:14"],
	)]


def test_records_screen_names_a_missing_agent(make_display, rendered, panels):
	stored_match(("", "bot", ""), RANDOM, "white", "illegal_action")
	screen = open_at(make_display, (1280, 720), False, app.PastRecordsScreen)

	(row,) = record_rows(screen, rendered, panels)
	assert {"Unknown player", "vs Random Bot (v1)", "White wins", "illegal move"} <= set(row)


def test_records_screen_keeps_classical_games_one_key_or_click_away(make_display, rendered, panels):
	match_id = stored_match()
	game_id = stored_game(OPENING)
	database.get_database().complete_game(game_id, "white", "checkmate", 4, 125)
	db_path = database.get_database().db_path
	before = db_path.read_bytes()
	screen = open_at(make_display, (1280, 720), False, app.PastRecordsScreen)

	click(screen, first_row_pos(screen))
	assert screen.selected_game_index == 0 and not screen.view_button.disabled
	assert press(screen, pygame.K_RETURN) == f"qreplay:{match_id}"
	assert click(screen, screen.view_button.rect.center) == f"qreplay:{match_id}"

	press(screen, pygame.K_TAB)
	assert screen.selected_game_index is None
	assert record_rows(screen, rendered, panels) == [sorted(
		[f"#{game_id}", "Player 1 vs Player 2", "White", "4", "2:05", "checkmate"])]
	assert "Winner" in rendered.values()
	click(screen, first_row_pos(screen))
	assert press(screen, pygame.K_RETURN) == f"replay:{game_id}"
	assert click(screen, screen.view_button.rect.center) == f"replay:{game_id}"

	click(screen, screen.toggle_button.rect.center)
	assert screen.view == "quantum" and screen.selected_game_index is None and screen.view_button.disabled
	assert press(screen, pygame.K_ESCAPE) == "menu"
	assert db_path.read_bytes() == before


def test_leaving_a_classical_replay_returns_to_the_classical_list(make_display, monkeypatch, tmp_path):
	stored_game(OPENING, total_moves=4)
	surface = make_display()
	open_records = app.MainMenu(surface).buttons["past_records"].rect.center
	row = first_row_pos(app.PastRecordsScreen(surface))
	screens: list = []

	class Spy(app.PastRecordsScreen):
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			screens.append(self)

	def pressed(pos):
		return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos)

	def keyed(key):
		return pygame.event.Event(pygame.KEYDOWN, key=key)

	frames = iter([[event] for event in (pressed(open_records), keyed(pygame.K_TAB), pressed(row),
		keyed(pygame.K_RETURN), keyed(pygame.K_ESCAPE), pygame.event.Event(pygame.QUIT))])
	monkeypatch.setattr(app, "PastRecordsScreen", Spy)
	monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "settings.json")
	monkeypatch.setattr(pygame.event, "get", lambda *a, **k: next(frames))
	monkeypatch.setattr(pygame, "quit", lambda: None)  # cached fonts must outlive this test

	app.run_pygame_app()

	assert len(screens) == 2
	assert screens[1].view == "classical"


@at_every_size
@created_or_resized
def test_records_screen_fits_the_window(make_display, rendered, panels, size, resized):
	screen = open_at(make_display, size, resized, app.PastRecordsScreen)
	texts = assert_layout(screen, rendered, panels)
	assert "No quantum matches yet. Play one from the main menu." in texts
	press(screen, pygame.K_TAB)
	assert "No classical games stored." in assert_layout(screen, rendered, panels)

	longest = ("Heuristic Bot v2", "bot", "v3/1500ms")
	stored_match(longest, ("W" * 60, "human", ""), result_type="no_legal_action", plies=400)
	stored_match(longest, longest, "white", "king_existence_zero")
	stored_match(HUMAN, longest, result_type="threefold_repetition")
	database.get_database().complete_game(
		database.get_database().start_game("W" * 60, "B" * 60), "white", "checkmate", 40, 3599)
	screen = open_at(make_display, size, resized, app.PastRecordsScreen)
	assert_layout(screen, rendered, panels)
	press(screen, pygame.K_TAB)
	assert_layout(screen, rendered, panels)


def test_records_screen_scrolls_through_the_newest_fifty_matches(make_display, rendered, panels):
	ids = [stored_match(end_time=f"2026-04-15T10:{minute:02d}:00") for minute in range(60)]
	screen = open_at(make_display, (800, 600), False, app.PastRecordsScreen)
	assert len(screen.games) == 50

	click(screen, first_row_pos(screen))
	for _ in range(60):
		press(screen, pygame.K_DOWN)
	rows = record_rows(screen, rendered, panels)
	assert len(rows) == screen.visible_rows and f"#{ids[10]}" in rows[-1]
	scroll_bar = screen.list_panel_x + screen.list_panel_width - 15
	for text, rect in draw_frame(screen, rendered, panels):
		if rect.y >= screen.list_panel_y + 60 and rect.bottom <= screen.list_panel_y + screen.list_panel_height:
			assert rect.right <= scroll_bar, (text, rect)

	# A taller window shows more rows, without leaving empty ones below the last match.
	make_display((1920, 1080))
	screen.resize(Recorder((1920, 1080)))
	rows = record_rows(screen, rendered, panels)
	assert len(rows) == screen.visible_rows and f"#{ids[10]}" in rows[-1]


def test_records_screen_keyboard_and_labels(make_display, rendered):
	ids = [stored_match(end_time=f"2026-04-15T10:{minute:02d}:00") for minute in range(12)][::-1]
	screen = app.PastRecordsScreen(make_display())
	screen.draw()
	assert {"Back", "Quantum matches • Enter replays • Tab shows classical games"} <= set(rendered.values())

	for key in (pygame.K_DOWN, pygame.K_UP):
		press(screen, pygame.K_TAB)
		press(screen, pygame.K_TAB)
		for _ in range(2):
			click(screen, first_row_pos(screen), button=5)
		press(screen, key)
		assert screen.selected_game_index == screen.scroll_offset == 2 and not screen.view_button.disabled
		assert press(screen, pygame.K_RETURN) == f"qreplay:{ids[2]}"
		press(screen, key)
		assert screen.selected_game_index == (3 if key == pygame.K_DOWN else 1)

	press(screen, pygame.K_TAB)  # the classical list is empty
	press(screen, pygame.K_DOWN)
	assert screen.selected_game_index is None and press(screen, pygame.K_RETURN) is None


def test_records_screen_does_not_call_two_time_limits_self_play(make_display, rendered, panels):
	stored_match(TIMED, ("Heuristic Bot v2", "bot", "v3/500ms"))
	screen = open_at(make_display, (1280, 720), False, app.PastRecordsScreen)

	(row,) = record_rows(screen, rendered, panels)
	assert "vs Heuristic Bot v2 (v3/500ms)" in row and "Self-play (both sides)" not in row


def test_records_screen_tab_starts_the_other_list_at_the_top(make_display):
	for minute in range(12):
		stored_match(end_time=f"2026-04-15T10:{minute:02d}:00")
	screen = app.PastRecordsScreen(make_display())
	click(screen, first_row_pos(screen), button=5)
	assert screen.scroll_offset == 1

	press(screen, pygame.K_TAB)
	assert screen.scroll_offset == 0
	press(screen, pygame.K_TAB)
	assert screen.scroll_offset == 0


# --- quantum replay (W5.3) ---


def played_match(max_full_moves: int = 4):
	"""Play and store a bot match; return its id and the position after every ply, ply 0 first."""
	config = app.MatchConfig("random_v1", "random_v1", seed=3, max_full_moves=max_full_moves)
	result = app.SimulationRunner(config).run()
	match_id = database.get_database().record_quantum_match(result)
	return match_id, [serialize_quantum_board(QuantumBoard())] + [r.board_state for r in result.action_records]


def open_replay(make_display, match_id: int):
	return app.QuantumReplayScreen(make_display(), match_id, app.AppSettings(sound_enabled=False))


def shown(screen) -> dict:
	return serialize_quantum_board(screen.engine.board)


def change_database(sql: str, *values) -> None:
	with database.get_database()._get_connection() as conn:
		conn.execute(sql, values)


def database_bytes() -> bytes:
	return database.get_database().db_path.read_bytes()


def test_replay_frames_are_the_stored_positions(make_display):
	match_id, frames = played_match()
	before = database_bytes()
	screen = open_replay(make_display, match_id)

	assert len(frames) == 9 and shown(screen) == frames[0]
	for ply in range(1, 9):
		press(screen, pygame.K_RIGHT)
		assert shown(screen) == frames[ply], ply
	press(screen, pygame.K_RIGHT)
	assert screen.analysis_cursor == 8 and shown(screen) == frames[8]
	for _ in range(4):
		press(screen, pygame.K_LEFT)
	assert shown(screen) == frames[4]
	for _ in range(9):
		press(screen, pygame.K_LEFT)
	assert screen.analysis_cursor == 0 and shown(screen) == frames[0]
	assert press(screen, pygame.K_ESCAPE) == "past_records"
	assert database_bytes() == before


def test_replay_shows_players_ply_action_and_the_result_at_the_end(make_display, rendered):
	match_id, _ = played_match()
	# A stored winner, on the match and in its last position, must not raise the result dialog.
	change_database("UPDATE quantum_matches SET winner = 'white', result_type = 'king_existence_zero'")
	change_database("UPDATE quantum_match_actions SET board_state_json ="
		" json_set(board_state_json, '$.winner', 'white') WHERE ply_number = 8")
	actions = database.get_database().get_quantum_match_actions(match_id)
	screen = open_replay(make_display, match_id)
	screen.draw()

	texts = set(rendered.values())
	assert "White: Random Bot (v1/250ms)  •  Black: Random Bot (v1/250ms)" in texts
	assert "Left/Right Step  •  Esc Back" in texts and "0/8" in texts
	assert "Random Bot (White)" in texts  # the side to move
	assert screen.status_message == "Ply 0/8 • starting position"
	assert screen.mode_buttons["prev"].disabled and not screen.mode_buttons["next"].disabled

	press(screen, pygame.K_RIGHT)
	screen.draw()
	assert screen.status_message == f"Ply 1/8 • White: {actions[0]['notation']}"
	assert screen.event_lines == actions[0]["events_json"][-5:]
	assert f"1. {actions[0]['notation']}" in rendered.values()

	for _ in range(7):
		press(screen, pygame.K_RIGHT)
	screen.draw()
	assert screen.status_message == f"Ply 8/8 • White wins: king captured • Black: {actions[7]['notation']}"
	assert screen.mode_buttons["next"].disabled and not screen.mode_buttons["prev"].disabled
	assert "Game Over" not in rendered.values()


def test_replay_cannot_be_played(make_display, monkeypatch):
	match_id, frames = played_match()
	before = database_bytes()

	def forbidden(*args, **kwargs):
		raise AssertionError("a replay only shows stored positions")

	# No runner, bot, rule check or move, now or when the screen is used.
	for owner, name in ((app.SimulationRunner, "__init__"), (app._BotSearch, "__init__"),
			(QuantumChessEngine, "legal_regular_targets"), (QuantumChessEngine, "legal_split_targets"),
			(QuantumChessEngine, "legal_merge_second_sources"), (QuantumChessEngine, "undo_move")):
		monkeypatch.setattr(owner, name, forbidden)
	screen = open_replay(make_display, match_id)
	for _ in range(2):
		press(screen, pygame.K_RIGHT)

	for key in (pygame.K_p, pygame.K_e, pygame.K_u, pygame.K_z, pygame.K_n, pygame.K_RETURN,
			pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_TAB, pygame.K_SPACE, pygame.K_HOME, pygame.K_END):
		assert press(screen, key) is None
		screen.draw()
	half = screen.square_size // 2
	squares = [(screen.board_offset_x + col * screen.square_size + half,
		screen.board_offset_y + row * screen.square_size + half) for row in range(8) for col in range(8)]
	for pos in [*squares, screen.undo_button.rect.center, screen.end_match_button.rect.center]:
		assert click(screen, pos) is None
		screen.draw()

	assert screen.analysis_paused and screen.analysis_cursor == 2 and shown(screen) == frames[2]
	assert database_bytes() == before


KING = '{"pieces": [{"piece_id": "k", "piece_type": "king", "color": "white", "origin": "e1", "branches": {"e1": %s}}]}'
UNREADABLE = "stored position is unreadable"
DETAILS = "some stored details are damaged"


@pytest.mark.parametrize("column, value, message", [
	("board_state_json", '{"turn": ', UNREADABLE),
	("board_state_json", "null", UNREADABLE),
	("board_state_json", "{}", UNREADABLE),
	("board_state_json", "[]", UNREADABLE),
	("board_state_json", '{"pieces": 7}', UNREADABLE),
	("board_state_json", '{"pieces": [{"piece_type": "dragon"}]}', UNREADABLE),
	("board_state_json", '{"move_number": Infinity}', UNREADABLE),
	("board_state_json", KING % '"half"', UNREADABLE),
	("board_state_json", KING % "1e999", UNREADABLE),
	("board_state_json", '{"pieces": [{"piece_id": "k", "piece_type": "king", "color": "white", "origin": ""}]}', UNREADABLE),
	("board_state_json", '{"pieces": [{"piece_id": "k", "piece_type": "king", "color": "white", "origin": "e1"}]}', UNREADABLE),
	("board_state_json", (KING % "1").replace('{"e1"', '{"z9"'), UNREADABLE),
	pytest.param("board_state_json", "[" * 200_000, UNREADABLE, id="nested too deeply"),
	("source_squares", "x", DETAILS),
	("target_squares", "x", DETAILS),
	("events_json", "x", DETAILS),
	("events_json", "{}", DETAILS),
	("events_json", "[1]", DETAILS),
])
def test_replay_names_a_damaged_ply_and_steps_on(make_display, column, value, message):
	match_id, frames = played_match()
	change_database(f"UPDATE quantum_match_actions SET {column} = ? WHERE ply_number = 2", value)
	before = database_bytes()
	screen = open_replay(make_display, match_id)

	for _ in range(2):
		press(screen, pygame.K_RIGHT)
	screen.draw()
	assert screen.status_message.startswith("Ply 2/8") and screen.status_message.endswith(message)
	if message == UNREADABLE:
		assert shown(screen)["pieces"] == []
	else:
		assert shown(screen) == frames[2]

	press(screen, pygame.K_RIGHT)
	assert shown(screen) == frames[3] and message not in screen.status_message
	assert database_bytes() == before


@pytest.mark.parametrize("lost", [3, 8], ids=["gap", "last ply"])
def test_replay_names_a_ply_that_is_not_stored(make_display, lost):
	match_id, frames = played_match()
	change_database("DELETE FROM quantum_match_actions WHERE ply_number = ?", lost)
	screen = open_replay(make_display, match_id)

	for ply in range(1, 9):
		press(screen, pygame.K_RIGHT)
		screen.draw()
		if ply == lost:
			assert screen.status_message.startswith(f"Ply {ply}/8")
			assert screen.status_message.endswith("this ply is not stored")
			assert shown(screen)["pieces"] == []
		else:
			assert shown(screen) == frames[ply], ply


def test_replay_does_not_choose_between_two_rows_for_one_ply(make_display):
	match_id, frames = played_match()
	change_database("UPDATE quantum_match_actions SET ply_number = 2 WHERE ply_number = 7")
	screen = open_replay(make_display, match_id)

	for _ in range(2):
		press(screen, pygame.K_RIGHT)
	assert screen.status_message.endswith(UNREADABLE) and shown(screen)["pieces"] == []
	press(screen, pygame.K_RIGHT)
	assert shown(screen) == frames[3]


@pytest.mark.parametrize("sql, message", [
	("DELETE FROM quantum_matches WHERE id = ?", "is no longer stored"),
	("UPDATE quantum_match_actions SET notation = CAST(x'ff' AS TEXT) WHERE match_id = ?", "cannot be read"),
	("UPDATE quantum_matches SET total_plies = 'x' WHERE id = ?", "cannot be read"),
	("UPDATE quantum_match_actions SET ply_number = 'x' WHERE match_id = ? AND ply_number = 2", "cannot be read"),
	("UPDATE quantum_matches SET total_plies = 8.5 WHERE id = ?", "cannot be read"),
	("UPDATE quantum_match_actions SET ply_number = 8.5 WHERE match_id = ? AND ply_number = 8", "cannot be read"),
], ids=["deleted", "undecodable", "text ply total", "text ply number", "broken ply total", "broken ply number"])
def test_replay_of_a_match_that_cannot_be_loaded_says_why(make_display, sql, message):
	match_id, _ = played_match()
	change_database(sql, match_id)
	screen = open_replay(make_display, match_id)

	press(screen, pygame.K_RIGHT)
	screen.draw()
	assert f"Match #{match_id}" in screen.status_message and message in screen.status_message
	assert screen.analysis_cursor == 0 and shown(screen)["pieces"] == []
	assert press(screen, pygame.K_ESCAPE) == "past_records"


@at_every_size
@created_or_resized
def test_quantum_replay_fits_the_window(make_display, rendered, panels, size, resized):
	match_id, _ = played_match(max_full_moves=20)
	change_database("UPDATE agents SET name = ?", "W" * 60)
	screen = open_at(make_display, size, resized, lambda surface: app.QuantumReplayScreen(
		surface, match_id, app.AppSettings(sound_enabled=False)))

	texts = assert_layout(screen, rendered, panels)
	assert {"Back", "Prev", "Next"} <= set(texts) and any(text.startswith("White: W") for text in texts)
	for _ in range(40):
		press(screen, pygame.K_RIGHT)
	texts = assert_layout(screen, rendered, panels)
	assert "40/40" in texts and any("move limit" in text for text in texts)


def test_leaving_a_quantum_replay_returns_to_the_quantum_list(make_display, monkeypatch, tmp_path):
	match_id, _ = played_match()
	surface = make_display()
	open_records = app.MainMenu(surface).buttons["past_records"].rect.center
	row = first_row_pos(app.PastRecordsScreen(surface))
	back = open_replay(lambda: surface, match_id).mode_buttons["back"].rect.center
	lists, replays = [], []

	class ListSpy(app.PastRecordsScreen):
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			lists.append(self)

	class ReplaySpy(app.QuantumReplayScreen):
		def __init__(self, *args, **kwargs):
			super().__init__(*args, **kwargs)
			replays.append(self.match_id)

	def pressed(pos):
		return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos)

	def keyed(key):
		return pygame.event.Event(pygame.KEYDOWN, key=key)

	frames = iter([[event] for event in (pressed(open_records), pressed(row), keyed(pygame.K_RETURN),
		keyed(pygame.K_ESCAPE), pressed(row), keyed(pygame.K_RETURN), pressed(back), pygame.event.Event(pygame.QUIT))])
	monkeypatch.setattr(app, "PastRecordsScreen", ListSpy)
	monkeypatch.setattr(app, "QuantumReplayScreen", ReplaySpy)
	monkeypatch.setattr(app, "SETTINGS_PATH", tmp_path / "settings.json")
	monkeypatch.setattr(pygame.event, "get", lambda *a, **k: next(frames))
	monkeypatch.setattr(pygame, "quit", lambda: None)  # cached fonts must outlive this test
	before = database_bytes()

	app.run_pygame_app()

	assert replays == [match_id, match_id]
	assert [screen.view for screen in lists] == ["quantum"] * 3
	assert database_bytes() == before


def test_the_default_font_has_every_character_the_window_draws():
	pygame.font.init()
	font = pygame.font.Font(None, 20)  # used when JetBrains Mono is not installed
	picture = lambda char: pygame.image.tobytes(font.render(char, True, "white"), "RGBA")
	characters = {char for char in Path(app.__file__).read_text(encoding="utf-8") if ord(char) > 127}
	# A character the font lacks is drawn as the same empty box as U+FFFF.
	assert [char for char in sorted(characters) if picture(char) == picture("\uffff")] == []
