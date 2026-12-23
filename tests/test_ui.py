"""Headless tests for the look, wording and controls of the redesigned window."""

import ast
import os
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

from backend import database
from backend.ai.actions import enumerate_legal_actions
from backend.ai.simulation import SimulationRunner
from backend.quantum.board import QuantumBoard
from backend.state import Color, PieceType, Position
from frontend import pygame_app as app
from frontend.assets import AssetLoader, get_asset_loader
from frontend.ui import theme, wording
from frontend.ui.board import BoardView, Links, _link_layer, find_links, partners
from frontend.ui.layout import match_layout
from frontend.ui.widgets import clip_text, sign, wrap_text

SIZES = [(800, 600), (1024, 768), (1199, 700), (1200, 700), (1280, 720), (1920, 1080), (2560, 1440)]
FRONTEND = Path(app.__file__).parent
# White has a split knight on f3 and h3, and a queen that is entangled with it.
ENTANGLED = ("split:g1->f3|h3", "split:b8->a6|c6", "regular:e2->e4", "regular:e7->e5", "regular:d1->h5", "regular:g8->f6")


def at(name: str) -> Position:
	return Position.from_algebraic(name)


@pytest.fixture
def open_window(monkeypatch):
	"""Return a function that opens a dummy window; the pointer starts outside it."""
	pygame.init()
	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: (-1, -1))
	return lambda size=(1280, 720): pygame.display.set_mode(size)


@pytest.fixture
def play(open_window):
	"""Return a function that opens a match between two people and plays some moves."""
	def start(moves=(), size=(1280, 720)):
		game = app.QuantumGameScreen(open_window(size), app.AppSettings(sound_enabled=False), app.MatchConfig(seed=2))
		for move in moves:
			actions = {action.short_label(): action for action in enumerate_legal_actions(game.engine)}
			game._commit_action(actions[move])
		return game

	return start


def press(screen, *keys, char: str = ""):
	"""Send key presses one by one and return the last answer."""
	answer = None
	for key in keys:
		answer = screen.handle_events([pygame.event.Event(pygame.KEYDOWN, key=key, unicode=char, mod=0)])
	return answer


def click(screen, pos, button: int = 1):
	return screen.handle_events([pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=button, pos=tuple(pos))])


def pixels(surface, area=None) -> bytes:
	return pygame.image.tobytes(surface.subsurface(area) if area else surface, "RGB")


# --- design tokens ---


def contrast(first, second) -> float:
	"""The WCAG contrast ratio of two colours."""
	def luminance(color):
		parts = [value / 255 for value in color]
		red, green, blue = (part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4 for part in parts)
		return 0.2126 * red + 0.7152 * green + 0.0722 * blue

	light, dark = sorted((luminance(first), luminance(second)), reverse=True)
	return (light + 0.05) / (dark + 0.05)


@pytest.mark.parametrize("text, surfaces", [
	("CHALK", ("BOARD", "SLATE", "RAISED", "HOVER", "WELL")),
	("DUST", ("BOARD", "SLATE", "RAISED", "WELL")),
	("YELLOW", ("BOARD", "SLATE", "WELL")),
	("CORAL", ("BOARD", "SLATE", "WELL")),
	("INK", ("CHALK", "YELLOW")),
])
def test_text_is_readable_on_every_surface_it_is_used_on(text, surfaces) -> None:
	for surface in surfaces:
		assert contrast(getattr(theme, text), getattr(theme, surface)) >= 4.5, (text, surface)


def ui_strings() -> list[str]:
	"""Every string of the window code except the docstrings."""
	strings = []
	for path in (FRONTEND / "pygame_app.py", *sorted((FRONTEND / "ui").glob("*.py"))):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		docstrings = {id(node.body[0].value) for node in ast.walk(tree)
			if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(node, clean=False)}
		strings += [node.value for node in ast.walk(tree)
			if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings]
	return strings


def test_the_bundled_fonts_have_every_character_of_the_window() -> None:
	pygame.font.init()
	characters = {char for text in ui_strings() for char in text if char.isprintable()}
	for face, path in theme.FONT_FILES.items():
		assert (FRONTEND.parent / path).is_file()
		font = theme.load_font(theme.TextStyle(face, 16))
		# A character that the font lacks is drawn as the same box as U+FFFF.
		box = pygame.image.tobytes(font.render("\uffff", True, "white"), "RGBA")
		assert [char for char in sorted(characters) if pygame.image.tobytes(font.render(char, True, "white"), "RGBA") == box] == []


def test_the_window_text_uses_no_long_dashes() -> None:
	assert [text for text in ui_strings() if "\u2014" in text or "\u2013" in text] == []


def test_a_missing_font_file_falls_back(monkeypatch, capsys) -> None:
	pygame.font.init()
	monkeypatch.setitem(theme.FONT_FILES, "gone", Path("assets/fonts/gone.ttf"))

	font = theme.load_font(theme.TextStyle("gone", 21))

	assert font.size("Quantum")[0] > 0 and "Font not loaded" in capsys.readouterr().out


@pytest.mark.parametrize("size", SIZES)
def test_the_parts_of_the_match_screen_never_overlap(size) -> None:
	layout = match_layout(*size)
	coordinates = pygame.Rect(layout.board.x - 22, layout.board.y, 22 + layout.board.width, layout.board.height + 24)
	parts = [layout.bar, coordinates, layout.left, layout.right, layout.strip]
	window = pygame.Rect((0, 0), size)
	for index, part in enumerate(parts):
		assert window.contains(part), part
		assert part.collidelist(parts[index + 1:]) == -1, part
	assert layout.board.width % 8 == 0


# --- assets ---


def test_the_board_list_leaves_out_thumbnails_originals_and_markers(open_window) -> None:
	loader = AssetLoader()
	files = {path.name for path in (loader.assets_dir / "images" / "board").iterdir()}
	leaked = {"horsey.selected.png", "horsey.move-dest.png", "horsey.last-move.png", "horsey.current-premove.png"}
	assert leaked <= files and any(name.endswith(".thumbnail.jpg") for name in files)

	boards = loader.list_available_boards()

	assert "blue.png" in boards and "horsey.jpg" in boards
	assert not leaked & set(boards)
	assert [name for name in boards if name.count(".") != 1] == []
	titles = [wording.file_title(name) for name in boards]
	assert len(set(titles)) == len(titles)


@pytest.mark.parametrize("name, title", [
	("blue-marble.jpg", "Blue Marble"), ("wood4.jpg", "Wood 4"), ("ic.png", "IC"), ("cburnett", "Cburnett")])
def test_file_names_become_titles(name, title) -> None:
	assert wording.file_title(name) == title


def test_placeholder_pieces_can_be_told_apart(open_window) -> None:
	loader = AssetLoader()
	pieces = {(kind, color): loader._create_placeholder_piece(kind, color) for kind in PieceType for color in Color}

	assert len({pygame.image.tobytes(piece, "RGBA") for piece in pieces.values()}) == 12
	for (_, color), piece in pieces.items():
		assert piece.get_size() == (128, 128)
		assert piece.get_at((64, 30))[:3] == (theme.CHALK if color == Color.WHITE else theme.INK)


# --- wording ---


def test_chances_and_pieces_are_named_for_people() -> None:
	assert [wording.percent(value) for value in (1.0, 0.5, 0.125, 0.0625)] == ["100%", "50%", "12.5%", "6.2%"]
	board = QuantumBoard()
	knight = board.pieces_at(at("b1"))[0][0]
	knight.branches = {at("b1"): 0.5, at("c3"): 0.5}
	assert wording.piece_label(knight, at("b1")) == "White Knight on b1 (50%)"


@pytest.mark.parametrize("notation, kind, text, squares", [
	("C:e2->e4", "regular", "e2-e4", "e2 e4"),
	("X:h5xf7", "capture", "h5xf7", "h5 f7"),
	("S:b1->a3|c3", "split", "b1-a3/c3", "b1 a3 c3"),
	("M:a3+c3->b1", "merge", "a3+c3-b1", "a3 c3 b1"),
	("something else", "other", "something else", ""),
])
def test_engine_notation_becomes_a_readable_move(notation, kind, text, squares) -> None:
	assert wording.read_move(notation) == (kind, text, tuple(at(name) for name in squares.split()))


def test_every_event_of_random_matches_is_put_into_words() -> None:
	events = {}
	for seed in range(4):
		config = app.MatchConfig("random_v1", "random_v1", seed=seed, max_full_moves=40, move_time_limit_ms=20)
		runner = SimulationRunner(config)
		runner.run()
		for record in runner.action_records:
			events.update(dict.fromkeys(record.events))

	assert len(events) > 100
	for event in events:
		note = wording.describe_event(event)
		assert note is None or (note[1] != event and "_" not in note[1] and "p=" not in note[1]), event


def test_observations_are_read_from_the_events() -> None:
	events = ["Step 1: observed white_queen_d1_1 at h5 with p=0.500 -> present.",
		"Step 2: observed black_pawn_f7_1 at f7 with p=0.250 -> absent.", "Something else happened."]
	assert wording.observations(events) == [(at("h5"), True), (at("f7"), False)]
	assert [wording.describe_event(event) for event in events] == [
		("present", "White Queen is on h5 (was 50%)"), ("absent", "Black Pawn is not on f7 (was 25%)"),
		("", "Something else happened.")]


def test_long_text_is_wrapped_and_shortened_to_its_width() -> None:
	pygame.font.init()
	font = theme.load_font(theme.SMALL)
	lines = wrap_text("White Knight may be blocked: 50% got through, 50% stayed on the square", font, 180, 2)
	assert len(lines) == 2 and lines[1].endswith("...")
	assert all(font.size(line)[0] <= 180 for line in lines)


# --- marks on the board ---


def test_links_name_the_other_squares_and_the_entangled_partners(play) -> None:
	board = play(ENTANGLED).engine.board
	queen, knight = (board.pieces_at(at(name))[0][0] for name in ("h5", "f3"))

	links = find_links(board, queen, at("h5"))

	assert links.siblings == (at("d1"),)
	assert links.entangled and {partner for _, partner in links.entangled} == {at("f3")}
	assert partners(board, queen) == [knight] and partners(board, knight) == [queen]


@pytest.mark.parametrize("other, drawn", [("h5", True), ("d6", True), ("f6", True), ("d5", False), ("e5", False)])
def test_only_squares_that_do_not_touch_get_a_line(open_window, other, drawn) -> None:
	assert bool(_link_layer(60, at("d4"), Links((at(other),), ()))) == drawn


def test_pointing_at_a_piece_shows_its_links_and_moving_away_hides_them(play, monkeypatch) -> None:
	game = play(ENTANGLED)
	game.observed_at -= 1000
	game.draw()
	quiet = pixels(game.screen, game.view.square(at("d1")))

	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: game.view.square(at("h5")).center)
	game.handle_events([])
	game.draw()
	assert game._focus_lines() == ["White Queen on h5 (50%)", "Also on d1 (50%)", "Entangled with White Knight"]
	assert pixels(game.screen, game.view.square(at("d1"))) != quiet

	monkeypatch.setattr(pygame.mouse, "get_pos", lambda: (-1, -1))
	game.handle_events([])
	game.draw()
	assert pixels(game.screen, game.view.square(at("d1"))) == quiet


def test_pieces_that_share_a_square_are_all_shown(open_window) -> None:
	screen, assets = open_window((480, 480)), get_asset_loader()
	board, view = QuantumBoard(), BoardView(0, 0, 60, assets)
	guests = [board.pieces_at(at(name))[0][0] for name in ("a1", "h8", "c1")]
	area = view.square(at("d4"))
	corners = [pygame.Rect(area.topleft, (24, 24)), pygame.Rect(area.x + 36, area.y + 36, 24, 24),
		pygame.Rect(area.x + 24, area.y + 24, 12, 12)]
	pictures = []
	for count in range(4):
		for index, guest in enumerate(guests):
			guest.branches = {at("d4"): 0.5 - index * 0.125} if index < count else {}
		screen.fill("gray")
		view.draw_pieces(screen, guests)
		pictures.append([pixels(screen, corner) for corner in corners])

	empty, _, two, three = pictures
	assert two[0] != empty[0] and two[1] != empty[1]  # both guests
	assert three[2] != two[2]  # the "+1" in the middle


def test_a_capture_marks_what_was_observed(play) -> None:
	game = play(ENTANGLED)
	capture = next(action for action in enumerate_legal_actions(game.engine)
		if action.is_capture and action.source == at("h5"))

	game._commit_action(capture)

	assert at("h5") in dict(game.observed)
	assert game.notes[0][0] in ("present", "absent") and "White Queen" in game.notes[0][1]
	assert not pixels(sign("present", 20, theme.CHALK)) == pixels(sign("absent", 20, theme.CHALK))  # not only by colour


# --- main menu and settings ---


def test_the_main_menu_is_used_with_the_keyboard(open_window) -> None:
	menu = app.MainMenu(open_window())
	assert press(menu, pygame.K_RETURN) == "new_game"
	assert press(menu, pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN) == "past_records"
	assert press(menu, pygame.K_DOWN, pygame.K_RETURN) == "settings"
	assert press(menu, pygame.K_UP, pygame.K_UP, pygame.K_UP, pygame.K_RETURN) == "quit"
	menu.draw()
	assert [name for name, button in menu.buttons.items() if button.focused] == ["quit"]


@pytest.fixture
def settings_screen(open_window, tmp_path):
	return app.SettingsScreen(open_window(), app.AppSettings(sound_enabled=False, path=tmp_path / "settings.json"))


@pytest.mark.parametrize("button", ["board_next_button", "piece_next_button"])
def test_the_settings_preview_shows_the_change_at_once(settings_screen, button) -> None:
	settings_screen.draw()
	before = pixels(settings_screen.screen, settings_screen.preview_rect)

	click(settings_screen, getattr(settings_screen, button).rect.center)
	settings_screen.draw()

	assert pixels(settings_screen.screen, settings_screen.preview_rect) != before
	assert app.AppSettings.load(settings_screen.settings.path) == settings_screen.settings


def test_settings_are_changed_with_the_keyboard(settings_screen) -> None:
	settings = settings_screen.settings
	board, pieces = settings.board_name, settings.piece_set

	press(settings_screen, pygame.K_DOWN, pygame.K_RIGHT)
	assert settings.board_name != board
	press(settings_screen, pygame.K_LEFT)
	assert settings.board_name == board
	press(settings_screen, pygame.K_DOWN, pygame.K_LEFT)
	assert settings.piece_set != pieces
	press(settings_screen, pygame.K_DOWN, pygame.K_RETURN)
	assert settings.sound_enabled and app.AppSettings.load(settings.path) == settings
	assert press(settings_screen, pygame.K_ESCAPE) == "menu"


def test_a_saved_board_that_is_no_longer_listed_is_replaced(open_window) -> None:
	settings = app.AppSettings(board_name="horsey.selected.png")
	screen = app.SettingsScreen(open_window(), settings)
	assert settings.board_name == screen.available_boards[0]


# --- match setup ---


def test_the_match_setup_is_used_with_the_keyboard(open_window) -> None:
	setup = app.GameSetupScreen(open_window(), app.AppSettings())
	press(setup, pygame.K_DOWN, pygame.K_RIGHT)  # White
	press(setup, pygame.K_DOWN, pygame.K_LEFT)  # Black
	press(setup, pygame.K_DOWN, pygame.K_RIGHT, pygame.K_RIGHT)  # thinking time
	press(setup, pygame.K_DOWN, pygame.K_RIGHT)  # pause
	press(setup, pygame.K_DOWN, pygame.K_RIGHT)  # seed
	for digit in "417":
		press(setup, ord(digit), char=digit)

	config = press(setup, pygame.K_RETURN)

	assert (config.white_controller_key, config.black_controller_key) == ("heuristic_v2", "human")
	assert (config.move_time_limit_ms, config.bot_delay_ms, config.seed) == (900, 250, 417)


def test_a_click_chooses_the_option_under_it(open_window) -> None:
	setup = app.GameSetupScreen(open_window(), app.AppSettings())
	click(setup, setup.player_choices["white"][2].rect.center)
	click(setup, setup.move_time_limit_button.segment(4).center)
	click(setup, setup.delay_button.segment(2).center)
	config = click(setup, setup.start_button.rect.center)
	assert (config.white_controller_key, config.move_time_limit_ms, config.bot_delay_ms) == ("simple_minimax_v1", 1500, 800)


def test_a_manual_seed_must_be_typed(open_window) -> None:
	setup = app.GameSetupScreen(open_window(), app.AppSettings())
	click(setup, setup.seed_mode_button.segment(1).center)
	assert press(setup, pygame.K_RETURN) is None
	assert "seed" in setup.status_message and setup.status_color == theme.CORAL
	press(setup, pygame.K_7, char="7")
	assert setup.status_message == "" and press(setup, pygame.K_RETURN).seed == 7


@pytest.mark.parametrize("size", SIZES)
def test_no_option_of_the_setup_is_cut_off(open_window, size) -> None:
	setup = app.GameSetupScreen(open_window(size), app.AppSettings())
	for control in (setup.move_time_limit_button, setup.delay_button, setup.seed_mode_button):
		for index, option in enumerate(control.options):
			assert clip_text(option, control.font, control.segment(index).width - 4) == option
	for rows in setup.player_choices.values():
		for row in rows:
			assert row.hint and row.hint_font.size(row.hint)[0] <= row.rect.width - 50


# --- help and review during a match ---


@pytest.mark.parametrize("key, char", [(pygame.K_h, "h"), (pygame.K_SLASH, "?")])
def test_help_opens_and_closes_with_its_keys(play, key, char) -> None:
	game = play()
	game.handle_events([])
	game.draw()
	before = pixels(game.screen)
	press(game, key, char=char)
	game.draw()
	assert game.help.open and pixels(game.screen) != before
	press(game, key, char=char)
	game.draw()
	assert not game.help.open and pixels(game.screen) == before


@pytest.mark.parametrize("size", [(800, 600), (1280, 720)])
def test_help_opens_and_closes_with_the_mouse(play, size) -> None:
	game = play(size=size)
	for spot in (game.help.close_button.rect.center, (2, 2)):
		click(game, game.help_button.rect.center)
		assert game.help.open
		click(game, (game.help.rect.x + 5, game.help.rect.y + 5))
		assert game.help.open  # a press on the sheet itself
		assert click(game, spot) is None and not game.help.open


def test_help_keeps_every_other_input_from_the_match(play) -> None:
	game = play(ENTANGLED)
	press(game, pygame.K_h)
	assert press(game, pygame.K_2) is None and game.mode == "regular"
	press(game, pygame.K_u)
	assert len(game.engine.board.move_log) == len(ENTANGLED)
	click(game, game.view.square(at("e4")).center)
	assert game.selected_piece_id is None
	assert press(game, pygame.K_ESCAPE) is None and not game.help.open  # Esc closes the sheet, not the match
	assert press(game, pygame.K_ESCAPE) == "menu"


def test_the_match_is_reviewed_with_buttons(play) -> None:
	game = play(ENTANGLED)
	click(game, game.pause_button.rect.center)
	assert game.analysis_paused
	click(game, game.review_buttons["prev"].rect.center)
	click(game, game.review_buttons["prev"].rect.center)
	assert game.analysis_cursor == len(ENTANGLED) - 2
	assert game.status_message == "Move 4 of 6. P resumes."
	click(game, game.review_buttons["next"].rect.center)
	assert game.analysis_cursor == len(ENTANGLED) - 1
	game.handle_events([])
	assert game.pause_button.text == "Resume"
	click(game, game.pause_button.rect.center)
	assert not game.analysis_paused and len(game.engine.board.move_log) == len(ENTANGLED)


# --- end of a match ---


@pytest.fixture
def finished(play):
	game = play(ENTANGLED)
	press(game, pygame.K_e)
	assert game._winner_popup_message()
	return game


@pytest.mark.parametrize("size", [(800, 600), (1280, 720)])
@pytest.mark.parametrize("button, answer", [("new_game", "new_game"), ("menu", "menu")])
def test_the_result_dialog_has_buttons(finished, open_window, size, button, answer) -> None:
	finished.resize(open_window(size))
	assert finished.dialog_rect.contains(finished.dialog_buttons[button].rect)
	assert click(finished, finished.dialog_buttons[button].rect.center) == answer


@pytest.mark.parametrize("key, answer", [
	(pygame.K_n, "new_game"), (pygame.K_RETURN, "new_game"), (pygame.K_ESCAPE, "menu")])
def test_the_result_dialog_has_keys(finished, key, answer) -> None:
	assert press(finished, key) == answer


def test_review_board_hides_the_dialog_and_result_brings_it_back(finished) -> None:
	click(finished, finished.dialog_buttons["review"].rect.center)
	assert finished.analysis_paused and finished._winner_popup_message() is None
	press(finished, pygame.K_LEFT)
	assert finished.analysis_cursor == len(ENTANGLED) - 1 and finished.pause_button.text == "Result"
	click(finished, finished.pause_button.rect.center)
	assert finished._winner_popup_message()


def test_the_dialog_covers_the_buttons_behind_it(finished) -> None:
	assert click(finished, finished.menu_button.rect.center) is None
	click(finished, finished.help_button.rect.center)
	assert not finished.help.open


# --- past records ---


@pytest.fixture
def records(open_window):
	"""The list of 20 stored classical games in a small window."""
	db = database.get_database()
	for _ in range(20):
		db.start_game("Ada", "Bruno")
	with db._get_connection() as connection:
		connection.execute("UPDATE games SET winner = 'white', result_type = 'checkmate', total_moves = 1,"
			" duration_seconds = 60, end_time = '2026-04-15T18:14:14'")
	return app.PastRecordsScreen(open_window((800, 600)), view="classical")


def wheel(turn: int, *extra):
	return [pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=turn, flipped=False), *extra]


def test_the_wheel_scrolls_the_records_once_per_turn(records) -> None:
	old_style = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=5, pos=(400, 300))
	records.handle_events(wheel(-1, old_style))
	assert records.scroll_offset == 1
	records.handle_events(wheel(-2))
	assert records.scroll_offset == 3
	records.handle_events(wheel(9))
	assert records.scroll_offset == 0
	records.handle_events(wheel(-99))
	assert records.scroll_offset == len(records.games) - records.visible_rows


def test_a_double_click_opens_a_record(records, monkeypatch) -> None:
	now = [1000]
	monkeypatch.setattr(pygame.time, "get_ticks", lambda: now[0])
	first, second = ((records.list_panel_x + 50, records.list_panel_y + 70 + row * records.row_height) for row in (0, 1))

	assert click(records, first) is None
	now[0] += app.DOUBLE_CLICK_MS + 1
	assert click(records, first) is None  # too slow
	now[0] += 100
	assert click(records, second) is None  # another row
	now[0] += 100
	assert click(records, second) == f"replay:{records.games[1]['id']}"


def test_the_record_tabs_say_which_list_is_shown(records) -> None:
	assert (records.current_tab.text, records.toggle_button.text) == ("Classical Games", "Quantum Matches")
	quantum, classical = records.toggle_button.rect.copy(), records.current_tab.rect.copy()
	click(records, quantum.center)
	assert records.view == "quantum" and records.current_tab.text == "Quantum Matches"
	assert (records.current_tab.rect, records.toggle_button.rect) == (quantum, classical)  # the tabs stay in place
