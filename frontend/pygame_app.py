"""The Pygame screens and the main loop. Colours, widgets, wording and board drawing live in `frontend/ui`."""

import pygame
from typing import Optional
from dataclasses import dataclass, field, replace
from pathlib import Path
import json
import sqlite3
import threading
import traceback
from backend.ai import (
	ActionKind,
	BotAction,
	CONTROLLER_ORDER,
	MatchConfig,
	SimulationRunner,
	controller_label,
	is_legal_action,
)
from backend.state import Color, PieceType, Position
from backend.quantum.board import QuantumBoard
from backend.quantum.constants import EPSILON as QUANTUM_EPSILON
from backend.quantum.entanglement import EntanglementManager
from backend.quantum.models import QuantumPiece
from backend.engine import ChessEngine
from backend.replay_state import deserialize_quantum_board, serialize_quantum_board
from backend.database import get_database
from frontend.assets import get_asset_loader
from frontend.ui import theme, wording
from frontend.ui.board import BoardView, find_links, partners
from frontend.ui.help import HelpOverlay, is_help_key
from frontend.ui.layout import column_layout, match_layout
from frontend.ui.theme import load_font
from frontend.ui.widgets import (
	Button,
	ChoiceRow,
	SegmentedControl,
	clip_text,
	draw_app_background,
	draw_focus,
	draw_panel,
	draw_scrim,
	draw_surface,
	draw_text,
	draw_tray,
	sign,
	wrap_text,
)

_MOVE_DEBUG = False  # set True to print move/legality traces for validation debugging

# Drawing takes processor time from a bot search, so a quiet match screen redraws only this often meanwhile.
BOT_SEARCH_REDRAW_MS = 50

DOUBLE_CLICK_MS = 400

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "settings.json"

FONT_FILE_CANDIDATES = tuple(theme.FONT_FILES.values())


class _BotSearch:
	"""One bot search on a daemon thread. The screen polls it and never waits for it."""

	_latest: Optional[threading.Thread] = None  # shared: a match that was left may still be searching

	def __init__(self, prepared):
		self.prepared = prepared
		self.decision = None
		self.error: Optional[BaseException] = None
		self.thread = _BotSearch._latest = threading.Thread(target=self._think, daemon=True)
		self.thread.start()

	@classmethod
	def busy(cls) -> bool:
		return cls._latest is not None and cls._latest.is_alive()

	def _think(self) -> None:
		# Only the prepared clone and controller are used here: no pygame, database or live engine.
		try:
			self.decision = SimulationRunner.think_bot_turn(self.prepared)
		except BaseException as error:
			self.error = error


@dataclass
class AppSettings:
	"""Runtime UI/game settings shared across screens."""
	board_name: str = "blue.png"
	piece_set: str = "cburnett"
	sound_enabled: bool = True
	# Set by load(); settings built without a file are never written.
	path: Optional[Path] = field(default=None, compare=False)

	@classmethod
	def load(cls, path: Path) -> "AppSettings":
		"""Read the saved choices; anything missing or invalid keeps its default."""
		settings = cls(path=path)
		try:
			saved = json.loads(path.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			return settings
		if not isinstance(saved, dict):
			return settings
		assets = get_asset_loader()
		valid = {
			"board_name": assets.list_available_boards(),
			"piece_set": assets.list_available_piece_sets(),
			"sound_enabled": [True, False],
		}
		for name, choices in valid.items():
			value = saved.get(name)
			if type(value) is type(getattr(settings, name)) and value in choices:
				setattr(settings, name, value)
		return settings

	def save(self) -> None:
		"""Write the choices to the settings file, if there is one."""
		if self.path is None:
			return
		choices = {name: value for name, value in vars(self).items() if name != "path"}
		try:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			self.path.write_text(json.dumps(choices), encoding="utf-8")
		except OSError as error:
			print(f"Could not save settings: {error}")


def _draw_heading(screen: pygame.Surface, back_button: Button, title: str) -> None:
	"""Draw the Back button and the screen title beside it."""
	back_button.draw(screen)
	draw_text(screen, load_font(theme.TITLE), title, theme.CHALK,
		midleft=(back_button.rect.right + theme.XL, back_button.rect.centery - 2))


def _move_focus(event: pygame.event.Event, focus: Optional[int], count: int) -> Optional[int]:
	"""Return the control that Up, Down or Tab leads to; other keys keep it."""
	back = event.key == pygame.K_UP or (event.key == pygame.K_TAB and getattr(event, "mod", 0) & pygame.KMOD_SHIFT)
	if not back and event.key not in (pygame.K_DOWN, pygame.K_TAB):
		return focus
	if focus is None:
		return count - 1 if back else 0
	return (focus + (-1 if back else 1)) % count


class MainMenu:
	"""The way into the app, beside the board after a first split."""

	def __init__(self, screen: pygame.Surface, settings: Optional[AppSettings] = None):
		self.settings = settings or AppSettings()
		strong, body = load_font(theme.HEADING), load_font(theme.BODY)
		self.buttons = {
			"new_game": Button(0, 0, 0, 0, "New Match", strong, "primary"),
			"past_records": Button(0, 0, 0, 0, "Past Records", body, "quiet", align="left"),
			"settings": Button(0, 0, 0, 0, "Settings", body, "quiet", align="left"),
			"quit": Button(0, 0, 0, 0, "Quit", body, "quiet", align="left"),
		}
		self.focus: Optional[int] = None  # set by the keyboard
		self.body_font = load_font(theme.HEADING)
		self.small_font = load_font(theme.SMALL)
		self.resize(screen)

	def resize(self, screen: pygame.Surface) -> None:
		"""Lay out the menu for a window; also called when the board theme or piece set may have changed."""
		self.screen = screen
		width, height = screen.get_size()
		small = width < 1100 or height < 680
		self.title_font = load_font(theme.DISPLAY_SMALL if small else theme.DISPLAY)
		self.title_step = 56 if small else 80
		files = 4 + (width >= 1600) + (width >= 2400)
		square = width * 53 // 100 // files
		self.picture = self._board_picture(square, files, height)
		self.picture_x = width - self.picture.get_width()

		self.text_x = theme.XXL + (width - 800) // 12
		self.text_width = self.picture_x - self.text_x - theme.XL
		self.tagline = wrap_text("Chess where a piece can stand on two squares at once.", self.body_font, self.text_width, 2)
		top_height, row = (52, 40) if small else (58, 44)
		block = 2 * self.title_step + 40 + len(self.tagline) * 28 + theme.XL + top_height + theme.M + 3 * row
		self.title_y = max(theme.L, (height - block) // 2 - theme.L)
		y = self.title_y + 2 * self.title_step + 40 + len(self.tagline) * 28 + theme.XL
		for name, button in self.buttons.items():
			if name == "new_game":
				button.rect = pygame.Rect(self.text_x, y, min(280, self.text_width), top_height)
				y += top_height + theme.M
			else:
				# The words, not the invisible edges, line up with the title.
				button.rect = pygame.Rect(self.text_x - theme.M, y, 200, row)
				y += row

	def _board_picture(self, square: int, files: int, height: int) -> pygame.Surface:
		"""Draw the kingside after White splits the g1 knight, the first move the README suggests."""
		assets = get_asset_loader()
		assets.load_board(self.settings.board_name)
		assets.load_pieces(self.settings.piece_set)
		board = QuantumBoard()
		source, near, far = (Position.from_algebraic(name) for name in ("g1", "f3", "h3"))
		knight = board.pieces_at(source)[0][0]
		knight.branches = {near: 0.5, far: 0.5}
		picture = pygame.Surface((square * files, height))
		view = BoardView(square * (files - 8), height - square * 8, square, assets)
		view.draw_base(picture)
		view.wash(picture, (source, near, far))
		for position in (near, far):
			view.mark(picture, "ring", position, theme.BLUE)
		view.draw_pieces(picture, board.pieces.values())
		view.draw_links(picture, near, find_links(board, knight, near))
		return picture

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Return the name of the chosen button, if one was chosen."""
		names = list(self.buttons)
		mouse_pos = pygame.mouse.get_pos()
		for button in self.buttons.values():
			button.update(mouse_pos)
		for event in events:
			if event.type == pygame.KEYDOWN:
				self.focus = _move_focus(event, self.focus, len(names))
				if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
					return names[self.focus or 0]
			for name, button in self.buttons.items():
				if button.is_clicked(event):
					return name
		return None

	def draw(self) -> None:
		draw_app_background(self.screen)
		self.screen.blit(self.picture, (self.picture_x, 0))
		for line, word in enumerate(("Quantum", "Chess")):
			draw_text(self.screen, self.title_font, word, theme.CHALK,
				topleft=(self.text_x - 4, self.title_y + line * self.title_step))
		y = self.title_y + 2 * self.title_step + 40
		for line in self.tagline:
			draw_text(self.screen, self.body_font, line, theme.DUST, topleft=(self.text_x, y))
			y += 28
		for index, button in enumerate(self.buttons.values()):
			button.focused = index == self.focus
			button.draw(self.screen)
		draw_text(self.screen, self.small_font, "F11 switches full screen on and off", theme.DUST,
			bottomleft=(self.text_x, self.screen.get_height() - theme.L))


class SettingsScreen:
	"""Board theme, piece set and sound, with a live preview."""

	def __init__(self, screen: pygame.Surface, settings: AppSettings):
		self.settings = settings
		self.label_font = load_font(theme.SMALL)
		self.value_font = load_font(theme.STRONG)

		self.assets = get_asset_loader()
		self.available_boards = sorted(self.assets.list_available_boards(), key=wording.file_title) or [settings.board_name]
		self.available_piece_sets = sorted(self.assets.list_available_piece_sets()) or [settings.piece_set]
		if settings.board_name not in self.available_boards:
			settings.board_name = self.available_boards[0]
		if settings.piece_set not in self.available_piece_sets:
			settings.piece_set = self.available_piece_sets[0]
		self.board_index = self.available_boards.index(settings.board_name)
		self.piece_index = self.available_piece_sets.index(settings.piece_set)

		body = load_font(theme.BODY)
		self.back_button = Button(0, 0, 96, 44, "Back", body)
		self.sound_button = Button(0, 0, 0, 0, "", self.value_font)
		self.board_prev_button = Button(0, 0, 0, 0, "", body, sign="previous")
		self.board_next_button = Button(0, 0, 0, 0, "", body, sign="next")
		self.piece_prev_button = Button(0, 0, 0, 0, "", body, sign="previous")
		self.piece_next_button = Button(0, 0, 0, 0, "", body, sign="next")
		self.focus: Optional[int] = None  # row that the keyboard acts on: board, pieces or sound
		self._refresh_labels()
		self.resize(screen)

	def _refresh_labels(self) -> None:
		self.sound_button.text = "On" if self.settings.sound_enabled else "Off"
		self.sound_button.sign = "chosen" if self.settings.sound_enabled else "open"
		self.settings.board_name = self.available_boards[self.board_index]
		self.settings.piece_set = self.available_piece_sets[self.piece_index]
		if self.assets.board_image is None or self.assets.current_board != self.settings.board_name:
			self.assets.load_board(self.settings.board_name)
		if not self.assets.piece_sprites or self.assets.current_piece_set != self.settings.piece_set:
			self.assets.load_pieces(self.settings.piece_set)

	def _change(self, row: int, step: int) -> None:
		"""Move one setting to its next or previous value and save it."""
		if row == 0:
			self.board_index = (self.board_index + step) % len(self.available_boards)
		elif row == 1:
			self.piece_index = (self.piece_index + step) % len(self.available_piece_sets)
		else:
			self.settings.sound_enabled = not self.settings.sound_enabled
		before = replace(self.settings)
		self._refresh_labels()
		if row == 2 or self.settings != before:
			self.settings.save()

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		steps = (
			(self.board_prev_button, 0, -1), (self.board_next_button, 0, 1),
			(self.piece_prev_button, 1, -1), (self.piece_next_button, 1, 1),
			(self.sound_button, 2, 1),
		)
		mouse_pos = pygame.mouse.get_pos()
		for button in (self.back_button, *(button for button, _, _ in steps)):
			button.update(mouse_pos)

		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "menu"
				self.focus = _move_focus(event, self.focus, 3)
				if self.focus is not None:
					if event.key in (pygame.K_LEFT, pygame.K_RIGHT):
						self._change(self.focus, 1 if event.key == pygame.K_RIGHT else -1)
					elif self.focus == 2 and event.key in (pygame.K_RETURN, pygame.K_SPACE):
						self._change(2, 1)
			if self.back_button.is_clicked(event):
				return "menu"
			for button, row, step in steps:
				if button.is_clicked(event):
					self._change(row, step)
		return None

	def draw(self) -> None:
		draw_app_background(self.screen)
		_draw_heading(self.screen, self.back_button, "Settings")
		rows = (
			("Board theme", wording.file_title(self.settings.board_name), self.board_index, len(self.available_boards)),
			("Piece set", wording.file_title(self.settings.piece_set), self.piece_index, len(self.available_piece_sets)),
		)
		for index, (area, (name, value, number, count)) in enumerate(zip(self.rows, rows)):
			draw_text(self.screen, self.label_font, name, theme.DUST, bottomleft=(area.x, area.y - 2))
			draw_text(self.screen, self.label_font, f"{number + 1} of {count}", theme.DUST, bottomright=(area.right, area.y - 2))
			draw_surface(self.screen, area, theme.WELL)
			room = area.width - 2 * area.height - theme.L
			draw_text(self.screen, self.value_font, clip_text(value, self.value_font, room), theme.CHALK, center=area.center)
			if index == self.focus:
				draw_focus(self.screen, area)
		sound = self.rows[2]
		draw_text(self.screen, self.label_font, "Sound", theme.DUST, bottomleft=(sound.x, sound.y - 2))
		self.sound_button.focused = self.focus == 2
		for button in (self.sound_button, self.board_prev_button, self.board_next_button,
				self.piece_prev_button, self.piece_next_button):
			button.draw(self.screen)
		self._draw_preview()

	def _draw_preview(self) -> None:
		"""Show every piece of the set, one in superposition, on the chosen board."""
		square = self.preview_rect.width // 6
		view = BoardView(*self.preview_rect.topleft, square, self.assets)
		pieces = [
			QuantumPiece("", kind, color, Position(row, column), {Position(row, column): 1.0})
			for row, color in ((0, Color.BLACK), (3, Color.WHITE))
			for column, kind in enumerate((PieceType.ROOK, PieceType.KNIGHT, PieceType.BISHOP,
				PieceType.QUEEN, PieceType.KING, PieceType.PAWN))
		]
		split = {Position(1, 1): 0.5, Position(2, 4): 0.5}
		pieces.append(QuantumPiece("", PieceType.QUEEN, Color.WHITE, Position(1, 1), split))
		split = {Position(2, 1): 0.25, Position(1, 4): 0.75}
		pieces.append(QuantumPiece("", PieceType.KNIGHT, Color.BLACK, Position(2, 1), split))
		self.screen.set_clip(self.preview_rect)
		view.draw_base(self.screen)
		view.draw_pieces(self.screen, pieces)
		self.screen.set_clip(None)
		draw_text(self.screen, self.label_font, "Saved as soon as you change something", theme.DUST,
			topleft=(self.preview_rect.x, self.preview_rect.bottom + theme.S))

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		width, height = screen.get_size()
		content = min(1120, width - 2 * theme.XXL)
		controls = min(380, content * 38 // 100)
		square = min((content - controls - theme.XL - theme.L) // 6, (height - 250) // 4)
		x, y = (width - content) // 2, max(36, (height - 4 * square) // 2 - 90)
		self.back_button.rect.topleft = (x, y)
		top = y + 44 + theme.XXL + theme.L
		self.preview_rect = pygame.Rect(x + content - 6 * square, top, 6 * square, 4 * square)
		self.rows = [pygame.Rect(x, top + 24 + index * 90, controls, 46) for index in range(3)]
		for area, before, after in (
			(self.rows[0], self.board_prev_button, self.board_next_button),
			(self.rows[1], self.piece_prev_button, self.piece_next_button),
		):
			before.rect = pygame.Rect(area.x, area.y, area.height, area.height)
			after.rect = pygame.Rect(area.right - area.height, area.y, area.height, area.height)
		self.sound_button.rect = pygame.Rect(*self.rows[2].topleft, 110, 46)


# One line about how each player plays.
PLAYER_HINTS = {
	"human": "Plays with the mouse on this screen",
	"heuristic_v2": "Weighs the outcomes and your replies",
	"simple_minimax_v1": "Opens from a small book and often splits",
}


class GameSetupScreen:
	"""Who plays, how long bots think and which random seed is used."""

	def __init__(self, screen: pygame.Surface, settings: AppSettings):
		self.settings = settings
		body, small, strong = (load_font(style) for style in (theme.BODY, theme.SMALL, theme.STRONG))
		self.body_font, self.small_font, self.strong_font = body, small, strong
		self.mono_font = load_font(theme.MONO)

		self.controller_options = list(CONTROLLER_ORDER)
		self.delay_options = [0, 250, 800]
		self.move_time_limit_options: list[int] = [120, 250, 500, 900, 1500]
		self.white_index = 0
		self.black_index = 1 if len(self.controller_options) > 1 else 0
		self.delay_index = 0
		self.move_time_limit_index = 1
		self.seed_mode = "auto"
		self.seed_text = ""
		self.seed_input_active = False
		self.status_message = ""
		self.status_color = theme.DUST

		self.back_button = Button(0, 0, 96, 44, "Back", body)
		self.start_button = Button(0, 0, 200, 52, "Start Match", load_font(theme.HEADING), "primary")
		self.player_choices = {
			side: [ChoiceRow(controller_label(key), PLAYER_HINTS.get(key, ""), strong, small) for key in self.controller_options]
			for side in ("white", "black")
		}
		self.move_time_limit_button = SegmentedControl([f"{limit} ms" for limit in self.move_time_limit_options], small)
		self.delay_button = SegmentedControl([f"{delay} ms" if delay else "None" for delay in self.delay_options], small)
		self.seed_mode_button = SegmentedControl(("Auto", "Manual"), small)
		self.focus: Optional[int] = None  # row that the keyboard acts on, in the order of `_change`
		self._refresh_labels()
		self.resize(screen)

	@property
	def white_button(self) -> ChoiceRow:
		"""The option after the chosen one; earlier versions had one button that stepped through them."""
		return self.player_choices["white"][(self.white_index + 1) % len(self.controller_options)]

	@property
	def black_button(self) -> ChoiceRow:
		return self.player_choices["black"][(self.black_index + 1) % len(self.controller_options)]

	def _refresh_labels(self) -> None:
		"""Bring every control in line with the chosen values."""
		for side, chosen in (("white", self.white_index), ("black", self.black_index)):
			for index, row in enumerate(self.player_choices[side]):
				row.selected = index == chosen
		self.move_time_limit_button.selected = self.move_time_limit_index
		self.move_time_limit_button.text = f"Move Limit: {self.move_time_limit_options[self.move_time_limit_index]} ms"
		self.delay_button.selected = self.delay_index
		self.delay_button.text = f"Bot Delay: {self.delay_options[self.delay_index]} ms"
		self.seed_mode_button.selected = int(self.seed_mode == "manual")
		self.seed_mode_button.text = f"Seed Mode: {self.seed_mode.capitalize()}"
		no_bot = all(self.controller_options[index] == "human" for index in (self.white_index, self.black_index))
		self.move_time_limit_button.disabled = self.delay_button.disabled = no_bot

	def _seed_value(self) -> Optional[int]:
		return int(self.seed_text) if self.seed_mode == "manual" and self.seed_text else None

	def _build_match_config(self) -> Optional[MatchConfig]:
		if self.seed_mode == "manual" and not self.seed_text:
			self.status_message = "Type a seed, or set Random seed to Auto."
			self.status_color = theme.CORAL
			self.seed_input_active = True
			return None

		return MatchConfig(
			white_controller_key=self.controller_options[self.white_index],
			black_controller_key=self.controller_options[self.black_index],
			white_name="Player 1",
			black_name="Player 2",
			seed=self._seed_value(),
			bot_delay_ms=self.delay_options[self.delay_index],
			move_time_limit_ms=self.move_time_limit_options[self.move_time_limit_index],
		)

	def _set_seed_mode(self, mode: str) -> None:
		self.seed_mode = mode
		self.seed_input_active = mode == "manual"
		self.status_message = ""
		if mode == "auto":
			self.seed_text = ""

	def _change(self, row: int, step: int) -> None:
		"""Step one row with the arrow keys: White, Black, thinking time, pause or seed."""
		players = len(self.controller_options)
		if row == 0:
			self.white_index = (self.white_index + step) % players
		elif row == 1:
			self.black_index = (self.black_index + step) % players
		elif row == 2 and not self.move_time_limit_button.disabled:
			self.move_time_limit_index = (self.move_time_limit_index + step) % len(self.move_time_limit_options)
		elif row == 3 and not self.delay_button.disabled:
			self.delay_index = (self.delay_index + step) % len(self.delay_options)
		elif row == 4:
			self._set_seed_mode("auto" if self.seed_mode == "manual" else "manual")
		self._refresh_labels()

	def _press(self, event: pygame.event.Event) -> None:
		"""Apply a click to the option under it."""
		for side, rows in self.player_choices.items():
			for index, row in enumerate(rows):
				if row.is_clicked(event):
					setattr(self, f"{side}_index", index)
		if self.move_time_limit_button.is_clicked(event):
			self.move_time_limit_index = self.move_time_limit_button.option_at(event.pos)
		elif self.delay_button.is_clicked(event):
			self.delay_index = self.delay_button.option_at(event.pos)
		elif self.seed_mode_button.is_clicked(event):
			mode = ("auto", "manual")[self.seed_mode_button.option_at(event.pos)]
			if mode != self.seed_mode:
				self._set_seed_mode(mode)
		else:
			self.seed_input_active = self.seed_mode == "manual" and self.seed_input_rect.collidepoint(event.pos)
		self._refresh_labels()

	def _controls(self) -> list[Button]:
		return [self.back_button, self.start_button, self.move_time_limit_button, self.delay_button, self.seed_mode_button,
			*self.player_choices["white"], *self.player_choices["black"]]

	def handle_events(self, events: list[pygame.event.Event]):
		mouse_pos = pygame.mouse.get_pos()
		for control in self._controls():
			control.update(mouse_pos)

		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "menu"
				if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
					config = self._build_match_config()
					if config is not None:
						return config
				self.focus = _move_focus(event, self.focus, 5)
				if self.focus is not None and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
					self._change(self.focus, 1 if event.key == pygame.K_RIGHT else -1)
				elif self.seed_input_active and self.seed_mode == "manual":
					if event.key == pygame.K_BACKSPACE:
						self.seed_text = self.seed_text[:-1]
					elif len(self.seed_text) < 18:
						char = getattr(event, "unicode", "")
						if char.isascii() and char.isdecimal():
							self.seed_text += char
							self.status_message = ""

			elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				if self.back_button.is_clicked(event):
					return "menu"
				if self.start_button.is_clicked(event):
					config = self._build_match_config()
					if config is not None:
						return config
				else:
					self._press(event)

		return None

	def draw(self) -> None:
		draw_app_background(self.screen)
		_draw_heading(self.screen, self.back_button, "New Match")

		for index, (side, area) in enumerate(self.side_areas.items()):
			draw_panel(self.screen, area)
			draw_text(self.screen, self.strong_font, side.capitalize(), theme.CHALK, topleft=(area.x + theme.L, area.y + 6))
			for row in self.player_choices[side]:
				row.draw(self.screen)
			if self.focus == index:
				draw_focus(self.screen, area)

		for index, (name, control) in enumerate((
			("Thinking time per move", self.move_time_limit_button),
			("Pause before a bot moves", self.delay_button),
			("Random seed", self.seed_mode_button),
		), start=2):
			draw_text(self.screen, self.body_font, name, theme.LINE if control.disabled else theme.CHALK,
				midleft=(self.content_rect.x, control.rect.centery))
			control.focused = self.focus == index
			control.draw(self.screen)
		self._draw_seed_field()

		self.start_button.draw(self.screen)
		if self.status_message:
			draw_text(self.screen, self.body_font, self.status_message, self.status_color,
				midleft=(self.content_rect.x, self.start_button.rect.centery))

	def _draw_seed_field(self) -> None:
		"""Draw the box for a typed seed, or what the automatic one means."""
		area = self.seed_input_rect
		if self.seed_mode == "auto":
			draw_text(self.screen, self.small_font, "A new one for every match", theme.DUST, midleft=(area.x, area.centery))
			return
		missing = self.status_color == theme.CORAL and self.status_message and not self.seed_text
		border = theme.CORAL if missing else theme.YELLOW if self.seed_input_active else theme.LINE
		draw_surface(self.screen, area, theme.WELL, border, 2 if self.seed_input_active else 1)
		x = area.x + theme.M
		if self.seed_text:
			x = draw_text(self.screen, self.mono_font, self.seed_text, theme.CHALK, midleft=(x, area.centery)).right + 1
		elif not self.seed_input_active:
			draw_text(self.screen, self.small_font, "Click to type digits", theme.DUST, midleft=(x, area.centery))
		else:
			draw_text(self.screen, self.small_font, "Digits only", theme.DUST, midleft=(x + 6, area.centery))
		if self.seed_input_active and pygame.time.get_ticks() % 1000 < 600:
			pygame.draw.rect(self.screen, theme.YELLOW, (x, area.centery - 10, 2, 20))

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		width, height = screen.get_size()
		content_width = min(760, width - 2 * theme.XXL)
		content_height = min(540, height - 128)
		area = self.content_rect = pygame.Rect(
			(width - content_width) // 2, max(120, (height - content_height) // 2 + 30), content_width, content_height)
		self.back_button.rect.topleft = (area.x, area.y - 84)

		tight = content_height < 520
		row_height, row_gap = (54, 10) if tight else (60, 20)
		side_width = (area.width - theme.L) // 2
		side_height = 38 + 3 * row_height + theme.S
		self.side_areas = {
			"white": pygame.Rect(area.x, area.y, side_width, side_height),
			"black": pygame.Rect(area.right - side_width, area.y, side_width, side_height),
		}
		for side, box in self.side_areas.items():
			for index, row in enumerate(self.player_choices[side]):
				row.rect = pygame.Rect(box.x + theme.S, box.y + 36 + index * row_height, box.width - 2 * theme.S, row_height - 2)

		control_x = area.x + 210
		y = area.y + side_height + (theme.L if tight else theme.XL)
		for control, control_width in (
			(self.move_time_limit_button, area.right - control_x),
			(self.delay_button, area.right - control_x),
			(self.seed_mode_button, 190),
		):
			control.rect = pygame.Rect(control_x, y, control_width, 42)
			y += 42 + row_gap
		seed = self.seed_mode_button.rect
		self.seed_input_rect = pygame.Rect(seed.right + theme.L, seed.y, area.right - seed.right - theme.L, seed.height)
		self.start_button.rect.bottomright = (area.right, area.bottom - (theme.M if tight else theme.S))


class PastRecordsScreen:
	"""Screen listing the stored quantum matches and classical games."""

	# How a stored result type reads in the list; others show their words.
	MATCH_ENDINGS = {
		"king_existence_zero": "king captured",
		"max_full_moves": "move limit",
		"threefold_repetition": "repetition",
		"no_legal_action": "no legal move",
		"illegal_action": "illegal move",
	}
	TAB_NAMES = {"quantum": "Quantum Matches", "classical": "Classical Games"}
	HEADER_HEIGHT = 60  # the first row starts this far below the top of the list

	def __init__(self, screen: pygame.Surface, view: str = "quantum"):
		self.font = load_font(theme.BODY)
		self.strong_font = load_font(theme.STRONG)
		self.small_font = load_font(theme.SMALL)
		self.mono_font = load_font(theme.MONO)

		self.db = get_database()
		self.records = {
			"quantum": self.db.get_recent_quantum_matches(limit=50),
			"classical": self.db.get_recent_games(limit=50),
		}
		self.row_height = 56
		self.visible_rows = 1

		self.back_button = Button(0, 0, 96, 44, "Back", self.font)
		self.view_button = Button(0, 0, 160, 44, "View Replay", self.strong_font, "primary")
		# The tab of the list that is not shown; the shown one is only a label.
		self.toggle_button = Button(0, 0, 170, 40, "", self.strong_font, "segment")
		self.current_tab = Button(0, 0, 170, 40, "", self.strong_font, "segment_on")
		self._show(view)
		self.resize(screen)

	def _show(self, view: str) -> None:
		"""Switch the list to the "quantum" or "classical" records."""
		self.view = view
		self.games = self.records[view]
		self.scroll_offset = 0
		self.selected_game_index = None
		self.hovered_index = None
		self.last_click: Optional[tuple[int, int]] = None  # (row, ticks), to notice a double click
		self.view_button.disabled = True
		self.current_tab.text = self.TAB_NAMES[view]
		self.toggle_button.text = self.TAB_NAMES["classical" if view == "quantum" else "quantum"]
		if hasattr(self, "tabs_x"):
			self._place_tabs()

	def _toggle_view(self) -> None:
		self._show("classical" if self.view == "quantum" else "quantum")

	def _open_selected(self) -> Optional[str]:
		"""Return the action that opens the selected row, if it can be opened."""
		if self.selected_game_index is None:
			return None
		prefix = "qreplay" if self.view == "quantum" else "replay"
		return f'{prefix}:{self.games[self.selected_game_index]["id"]}'

	def _place_tabs(self) -> None:
		quantum, classical = self.current_tab, self.toggle_button
		if self.view == "classical":
			quantum, classical = classical, quantum
		quantum.rect.topleft = (self.tabs_x + 3, self.tabs_y)
		classical.rect.topleft = (quantum.rect.right, self.tabs_y)

	def resize(self, screen: pygame.Surface) -> None:
		"""Lay out the list for a window; it always ends with a whole row."""
		self.screen = screen
		width, height = screen.get_size()
		self.list_panel_width = min(1000, width - 2 * theme.XL)
		self.list_panel_x = (width - self.list_panel_width) // 2
		self.list_panel_y = 144
		self.visible_rows = max(1, (height - self.list_panel_y - self.HEADER_HEIGHT - theme.S - 48) // self.row_height)
		self.list_panel_height = self.HEADER_HEIGHT + self.visible_rows * self.row_height + theme.S
		self.back_button.rect.topleft = (self.list_panel_x, 24)
		self.tabs_x, self.tabs_y = self.list_panel_x, 90
		self._place_tabs()
		self.view_button.rect.topright = (self.list_panel_x + self.list_panel_width, 88)
		self._scroll(0)  # a taller window must not keep the list scrolled past its last row

	def _scroll(self, rows: int) -> None:
		last = max(0, len(self.games) - self.visible_rows)
		self.scroll_offset = max(0, min(last, self.scroll_offset + rows))

	def _select(self, index: int) -> None:
		self.selected_game_index = index
		self.view_button.disabled = False
		if index < self.scroll_offset:
			self.scroll_offset = index
		elif index >= self.scroll_offset + self.visible_rows:
			self.scroll_offset = index - self.visible_rows + 1

	def _is_double_click(self, index: int) -> bool:
		now, before = pygame.time.get_ticks(), self.last_click
		self.last_click = (index, now)
		return before is not None and before[0] == index and now - before[1] <= DOUBLE_CLICK_MS

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle past records screen events."""
		mouse_pos = pygame.mouse.get_pos()
		for button in (self.back_button, self.view_button, self.toggle_button):
			button.update(mouse_pos)
		# Pygame reports one turn of the wheel both as MOUSEWHEEL and as button 4 or 5.
		wheel_events = any(event.type == pygame.MOUSEWHEEL for event in events)

		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'menu'
				elif event.key in (pygame.K_UP, pygame.K_DOWN) and self.games:
					if self.selected_game_index is None:
						self._select(self.scroll_offset)
					else:
						step = -1 if event.key == pygame.K_UP else 1
						self._select(max(0, min(len(self.games) - 1, self.selected_game_index + step)))
				elif event.key == pygame.K_TAB:
					self._toggle_view()
				elif event.key == pygame.K_RETURN:
					action = self._open_selected()
					if action:
						return action

			elif event.type == pygame.MOUSEWHEEL:
				self._scroll(-event.y)

			elif event.type == pygame.MOUSEBUTTONDOWN:
				if event.button in (4, 5) and not wheel_events:
					self._scroll(-1 if event.button == 4 else 1)
				elif self.back_button.is_clicked(event):
					return 'menu'
				elif self.view_button.is_clicked(event):
					return self._open_selected()
				elif self.toggle_button.is_clicked(event):
					self._toggle_view()
				elif event.button == 1:
					clicked_index = self._get_clicked_game_index(event.pos)
					if clicked_index is not None:
						self._select(clicked_index)
						if self._is_double_click(clicked_index):
							return self._open_selected()

		self.hovered_index = self._get_clicked_game_index(mouse_pos)
		return None

	def _get_clicked_game_index(self, mouse_pos: tuple[int, int]) -> Optional[int]:
		"""Get the index of the row under a point."""
		top = self.list_panel_y + self.HEADER_HEIGHT
		rows = pygame.Rect(self.list_panel_x, top, self.list_panel_width, self.visible_rows * self.row_height)
		if not rows.collidepoint(mouse_pos):
			return None
		index = (mouse_pos[1] - top) // self.row_height + self.scroll_offset
		return index if index < len(self.games) else None

	@staticmethod
	def _game_row(game: dict) -> tuple[tuple, dict, str]:
		"""Return a classical row: first-line texts, second lines by column, who won."""
		duration = game['duration_seconds']
		first_line = (
			f"#{game['id']}",
			f"{game['white_player']} vs {game['black_player']}",
			game['winner'].capitalize() if game['winner'] else 'Draw',
			str(game['total_moves']),
			f"{duration // 60}:{duration % 60:02d}",
		)
		return first_line, {2: game['result_type']}, game['winner'] or "draw"

	@staticmethod
	def _agent_label(match: dict, side: str) -> str:
		name, version = match[f"{side}_name"], match[f"{side}_version"]
		if not name:
			return "Unknown player"
		return f"{name} ({version})" if version else name

	@classmethod
	def _match_outcome(cls, match: dict) -> tuple[str, Optional[str]]:
		"""Return the stored result of a quantum match and how it ended, in words."""
		ending = match["result_type"]
		if match["winner"]:
			result = f"{match['winner'].capitalize()} wins"
		elif ending in (None, "aborted", "incomplete"):
			result, ending = "Aborted", "not finished"
		else:
			result = "Draw"
		if ending:
			ending = cls.MATCH_ENDINGS.get(ending, ending.replace("_", " "))
		return result, ending

	def _match_row(self, match: dict) -> tuple[tuple, dict, str]:
		"""Return a quantum match row in the same shape as `_game_row`."""
		result, ending = self._match_outcome(match)
		self_play = match["white_agent_id"] == match["black_agent_id"]
		opponent = "Self-play (both sides)" if self_play else f"vs {self._agent_label(match, 'black')}"
		# Stored as ISO text; sliced, not parsed, so an odd old value cannot fail.
		stamp = str(match["end_time"])
		white = self._agent_label(match, "white")
		first_line = (f"#{match['id']}", white, result, str(match["total_plies"]), stamp[:10])
		return first_line, {1: opponent, 2: ending, 4: stamp[11:16]}, match["winner"] or result.lower()

	# Fill, border and text of the result label: the winner's piece colour, or no fill without a winner.
	RESULT_COLORS = {
		"white": (theme.CHALK, None, theme.INK),
		"black": (theme.INK, theme.CHALK, theme.CHALK),
		"draw": (None, theme.DUST, theme.CHALK),
		"aborted": (None, None, theme.DUST),
	}

	def draw(self) -> None:
		"""Draw the past records screen."""
		draw_app_background(self.screen)
		_draw_heading(self.screen, self.back_button, "Past Records")
		draw_tray(self.screen, (self.current_tab, self.toggle_button))
		self.current_tab.draw(self.screen)
		self.toggle_button.draw(self.screen)
		self.view_button.draw(self.screen)

		panel = pygame.Rect(self.list_panel_x, self.list_panel_y, self.list_panel_width, self.list_panel_height)
		draw_panel(self.screen, panel)
		if self.view == "quantum":
			headers = ("Match", "Players", "Result", "Moves", "Date")
			fractions = (0.10, 0.52, 0.72, 0.83)
			hint = "Quantum matches • Enter replays • Tab shows classical games"
		else:
			headers = ("Game", "Players", "Winner", "Moves", "Duration")
			fractions = (0.10, 0.56, 0.73, 0.84)
			hint = "Classical games • Enter replays • Tab shows quantum matches"
		columns = [panel.x + theme.XL] + [panel.x + int(panel.width * fraction) for fraction in fractions]
		columns[1] = max(columns[1], columns[0] + 60)
		top = panel.y + self.HEADER_HEIGHT
		for header, x in zip(headers, columns):
			draw_text(self.screen, self.small_font, header, theme.DUST, midleft=(x, panel.y + 34))
		pygame.draw.line(self.screen, theme.LINE, (panel.x + theme.M, top - 6), (panel.right - theme.M, top - 6))
		draw_text(self.screen, self.small_font, hint, theme.DUST, topright=(panel.right, panel.bottom + theme.M))

		if not self.games:
			empty = (
				"No quantum matches yet. Play one from the main menu." if self.view == "quantum"
				else "No classical games stored."
			)
			draw_text(self.screen, self.font, empty, theme.CHALK, center=panel.center)
			return

		for offset, game in enumerate(self.games[self.scroll_offset:self.scroll_offset + self.visible_rows]):
			index = offset + self.scroll_offset
			row = pygame.Rect(panel.x + theme.S, top + offset * self.row_height, panel.width - 32, self.row_height)
			self._draw_row(row, game, columns, index)

		if len(self.games) > self.visible_rows:
			track = self.visible_rows * self.row_height - theme.S
			length = max(30, track * self.visible_rows // len(self.games))
			travel = (track - length) * self.scroll_offset // (len(self.games) - self.visible_rows)
			draw_surface(self.screen, pygame.Rect(panel.right - 14, top + travel, 6, length), theme.LINE)
		noun = "matches" if self.view == "quantum" else "games"
		last = min(len(self.games), self.scroll_offset + self.visible_rows)
		draw_text(self.screen, self.small_font, f"{self.scroll_offset + 1} to {last} of {len(self.games)} {noun}", theme.DUST,
			topleft=(panel.x, panel.bottom + theme.M))

	def _draw_row(self, row: pygame.Rect, game: dict, columns: list[int], index: int) -> None:
		if index == self.selected_game_index:
			draw_surface(self.screen, row.inflate(0, -4), theme.RAISED, theme.YELLOW, 2)
		elif index == self.hovered_index:
			draw_surface(self.screen, row.inflate(0, -4), theme.RAISED)
		first_line, second_line, result = self._match_row(game) if self.view == "quantum" else self._game_row(game)
		fonts = (self.mono_font, self.strong_font, self.small_font, self.mono_font, self.mono_font)
		for column, (x, text, font) in enumerate(zip(columns, first_line, fonts)):
			below = second_line.get(column)
			room = (columns[column + 1] if column < 4 else row.right) - x - theme.M
			middle = row.y + (17 if below else row.height // 2)
			color = theme.CHALK
			if column == 2:
				fill, border, color = self.RESULT_COLORS.get(result, self.RESULT_COLORS["draw"])
				pad = theme.S if fill or border else 0
				if pad:
					box = pygame.Rect(0, 0, font.size(text)[0] + 2 * pad, 22)
					box.midleft = (x, middle)
					draw_surface(self.screen, box, fill, border)
				x += pad
			draw_text(self.screen, font, clip_text(text, font, room), color, midleft=(x, middle))
			if below:
				font = self.mono_font if column == 4 else self.small_font
				draw_text(self.screen, font, clip_text(below, font, room), theme.DUST, midleft=(columns[column], row.y + 41))


def _transport(font: pygame.font.Font) -> dict[str, Button]:
	"""The buttons that both replays have in the toolbar."""
	return {
		"back": Button(0, 0, 0, 0, "Back", font, key="Esc"),
		**{name.lower(): Button(0, 0, 0, 0, name, font) for name in ("First", "Prev", "Next", "Last")},
	}


def _place_transport(bar: pygame.Rect, buttons: dict[str, Button]) -> pygame.Rect:
	"""Place the replay buttons in the toolbar and return the area for the progress between them."""
	inner = bar.inflate(-2 * theme.M, -2 * 6)
	step = 72 if bar.width > 900 else 60
	progress = pygame.Rect(0, inner.y, 200 if bar.width > 900 else 150, inner.height)
	progress.centerx = bar.centerx + (0 if bar.width > 900 else 60)
	buttons["back"].rect = pygame.Rect(inner.x, inner.y, 104, inner.height)
	for name, left in (
		("prev", progress.x - theme.M - step), ("first", progress.x - theme.M - 2 * step - theme.S),
		("next", progress.right + theme.M), ("last", progress.right + theme.M + step + theme.S),
	):
		buttons[name].rect = pygame.Rect(left, inner.y, step, inner.height)
	return progress


def _draw_transport(screen, bar: pygame.Rect, buttons: dict[str, Button], area: pygame.Rect, font, text: str,
		done: int, count: int) -> None:
	"""Draw the replay toolbar with a counter above a line that fills up."""
	draw_surface(screen, bar, theme.SLATE)
	for button in buttons.values():
		button.draw(screen)
	draw_text(screen, font, text, theme.CHALK, center=(area.centerx, area.y + 12))
	track = pygame.Rect(area.x, area.bottom - 11, area.width, 4)
	pygame.draw.rect(screen, theme.WELL, track)
	pygame.draw.rect(screen, theme.YELLOW, (*track.topleft, track.width * done // max(1, count), 4))


class GameReplayScreen:
	"""Screen to replay a past classical game move by move."""

	def __init__(self, screen: pygame.Surface, game_id: int, settings: Optional[AppSettings] = None):
		self.game_id = game_id
		self.settings = settings or AppSettings()
		self.font = load_font(theme.BODY)
		self.strong_font = load_font(theme.STRONG)
		self.small_font = load_font(theme.SMALL)
		self.mono_font = load_font(theme.MONO)

		self.db = get_database()
		self.game_data = self.db.get_game_by_id(game_id)
		all_moves = self.db.get_game_moves(game_id)
		if not self.game_data:
			raise ValueError(f"Game {game_id} not found in database")

		self.assets = get_asset_loader()
		self.assets.load_board(self.settings.board_name)
		self.assets.load_pieces(self.settings.piece_set)

		self.moves = self._validate_and_filter_moves(all_moves)
		self.engine = ChessEngine()
		self.current_move_index = 0
		self.max_moves = len(self.moves)
		self.last_move_from = None
		self.last_move_to = None

		buttons = _transport(self.small_font)
		self.back_button = buttons["back"]
		self.first_button = buttons["first"]
		self.prev_button = buttons["prev"]
		self.next_button = buttons["next"]
		self.last_button = buttons["last"]
		self.resize(screen)
		self._update_button_states()

	def _buttons(self) -> dict[str, Button]:
		return {"back": self.back_button, "first": self.first_button, "prev": self.prev_button,
			"next": self.next_button, "last": self.last_button}

	def _validate_and_filter_moves(self, all_moves: list) -> list:
		"""Return the stored moves up to the first missing or failing one."""
		test_engine = ChessEngine()
		valid_moves = []

		for number, move in enumerate(all_moves, start=1):
			if move['move_number'] != number:
				break
			try:
				success = test_engine.make_move(
					Position.from_algebraic(move['from_pos']),
					Position.from_algebraic(move['to_pos']),
				)
			except Exception:
				break
			# The promotion piece was never stored, so it is not guessed.
			if not success or test_engine.promotion_pending:
				break
			valid_moves.append(move)

		# total_moves also reveals moves missing after the last stored one.
		self.replay_incomplete = len(valid_moves) < max(len(all_moves), self.game_data['total_moves'])
		return valid_moves

	def _update_button_states(self):
		"""Update enabled/disabled state of navigation buttons."""
		self.first_button.disabled = self.current_move_index == 0
		self.prev_button.disabled = self.current_move_index == 0
		self.next_button.disabled = self.current_move_index >= self.max_moves
		self.last_button.disabled = self.current_move_index >= self.max_moves

	def _apply_moves_up_to_index(self):
		"""Reset board and apply all moves up to current index."""
		# Reset engine to initial state
		self.engine = ChessEngine()
		self.last_move_from = None
		self.last_move_to = None

		# Apply each move up to current index
		# Since moves are pre-validated, they should all succeed
		for i in range(min(self.current_move_index, len(self.moves))):
			move = self.moves[i]
			
			from_pos = Position.from_algebraic(move['from_pos'])
			to_pos = Position.from_algebraic(move['to_pos'])
			
			# Make the move (pre-validated, so should succeed)
			self.engine.make_move(from_pos, to_pos)
			
			# Save last move for highlighting
			if i == self.current_move_index - 1:
				self.last_move_from = from_pos
				self.last_move_to = to_pos

	def _go_to(self, index: int) -> None:
		"""Show the position after `index` moves."""
		index = max(0, min(self.max_moves, index))
		if index != self.current_move_index:
			self.current_move_index = index
			self._apply_moves_up_to_index()
			self._update_button_states()

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle replay screen events."""
		mouse_pos = pygame.mouse.get_pos()
		for button in self._buttons().values():
			button.update(mouse_pos)

		for event in events:
			current = self.current_move_index
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'past_records'
				targets = {pygame.K_LEFT: current - 1, pygame.K_RIGHT: current + 1, pygame.K_HOME: 0, pygame.K_END: self.max_moves}
				self._go_to(targets.get(event.key, current))
			elif self.back_button.is_clicked(event):
				return 'past_records'
			elif self.first_button.is_clicked(event):
				self._go_to(0)
			elif self.prev_button.is_clicked(event):
				self._go_to(current - 1)
			elif self.next_button.is_clicked(event):
				self._go_to(current + 1)
			elif self.last_button.is_clicked(event):
				self._go_to(self.max_moves)

		return None

	def _position_text(self) -> str:
		if self.replay_incomplete and self.current_move_index >= self.max_moves:
			return "Replay incomplete: stored moves end here"
		if self.current_move_index == 0:
			return "Starting Position"
		if self.current_move_index >= self.max_moves:
			return "Final Position"
		turn = self.engine.board.turn.value.capitalize()
		return f"Move {self.current_move_index} was {self.moves[self.current_move_index - 1]['notation']}. {turn} is next."

	def draw(self) -> None:
		"""Draw the replay screen."""
		draw_app_background(self.screen)
		_draw_transport(self.screen, self.bar_rect, self._buttons(), self.progress_rect, self.small_font,
			f"Move {self.current_move_index} / {self.max_moves}", self.current_move_index, self.max_moves)

		self.view.draw_base(self.screen)
		if self.last_move_from and self.last_move_to:
			self.view.wash(self.screen, (self.last_move_from, self.last_move_to))
		if self.engine.board.is_check:
			king_pos = self.engine._find_king(self.engine.board.turn)
			if king_pos:
				self.view.mark(self.screen, "target", king_pos, theme.CORAL)
		for piece in self.engine.board.pieces:
			if piece.primary_position:
				size = (self.square_size, self.square_size)
				sprite = self.assets.get_piece_sprite(piece.piece_type, piece.color, size)
				if sprite:
					self.screen.blit(sprite, self.view.square(piece.primary_position))
		self.view.draw_coordinates(self.screen, self.small_font)
		self._draw_move_panel()

		draw_panel(self.screen, self.strip_rect)
		incomplete = self.replay_incomplete and self.current_move_index >= self.max_moves
		draw_text(self.screen, self.font, self._position_text(), theme.CORAL if incomplete else theme.CHALK,
			midleft=(self.strip_rect.x + theme.L, self.strip_rect.centery))

	def _draw_move_panel(self) -> None:
		"""Draw the players, the result and the move list."""
		panel = pygame.Rect(self.move_panel_x, self.move_panel_y, self.move_panel_width, self.move_panel_height)
		draw_panel(self.screen, panel)
		x, room = panel.x + theme.L, panel.width - 2 * theme.L
		winner = self.game_data['winner']
		for line, (text, font, color) in enumerate((
			(f"Game #{self.game_id}: {winner.capitalize() + ' won' if winner else 'draw'}", self.strong_font, theme.CHALK),
			(f"White: {self.game_data['white_player']}", self.small_font, theme.DUST),
			(f"Black: {self.game_data['black_player']}", self.small_font, theme.DUST),
		)):
			draw_text(self.screen, font, clip_text(text, font, room), color, topleft=(x, panel.y + theme.M + line * 25))
		top = panel.y + 98
		pygame.draw.line(self.screen, theme.LINE, (x, top - 6), (panel.right - theme.L, top - 6))
		if not self.moves:
			draw_text(self.screen, self.small_font, "No moves to replay.", theme.DUST, topleft=(x, top + theme.S))
			return

		step = 24
		visible = (panel.bottom - theme.S - top) // step
		start = max(0, min(self.max_moves - visible, self.current_move_index - visible // 2))
		for line, index in enumerate(range(start, min(self.max_moves, start + visible))):
			move, y = self.moves[index], top + line * step
			if index == self.current_move_index - 1:
				draw_surface(self.screen, pygame.Rect(panel.x + theme.S, y, panel.width - 2 * theme.S, step), theme.RAISED, theme.YELLOW)
			mark = " #" if move['is_checkmate'] else " +" if move['is_check'] else ""
			text = f"{index + 1}. {'White' if move['color'] == 'white' else 'Black'}: {move['notation']}{mark}"
			draw_text(self.screen, self.mono_font, clip_text(text, self.mono_font, room),
				theme.CHALK if index < self.current_move_index else theme.DUST, midleft=(x, y + step // 2))

	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the replay screen when window dimensions change."""
		self.screen = screen
		layout = column_layout(*screen.get_size())
		self.bar_rect, self.strip_rect = layout.bar, layout.strip
		self.board_offset_x, self.board_offset_y = layout.board.topleft
		self.board_size = layout.board.width
		self.square_size = self.board_size // 8
		self.view = BoardView(*layout.board.topleft, self.square_size, self.assets)
		self.move_panel_x, self.move_panel_y, self.move_panel_width, self.move_panel_height = layout.right
		self.progress_rect = _place_transport(layout.bar, self._buttons())


class QuantumGameScreen:
	"""Main gameplay screen driven by the quantum rules engine."""

	def __init__(
		self,
		screen: pygame.Surface,
		settings: Optional[AppSettings] = None,
		match_config: Optional[MatchConfig] = None,
	):
		self.settings = settings or AppSettings()
		self.match_config = match_config or MatchConfig()
		self.runner = SimulationRunner(self.match_config)
		self.engine = self.runner.engine
		self.db = get_database()
		self.initial_board_state = serialize_quantum_board(self.engine.board)

		self._prepare_drawing()
		if self.settings.sound_enabled:
			self.assets.load_sounds()
		else:
			self.assets.sounds = {}

		font = self.small_font
		self.mode = "regular"
		self.mode_buttons: dict[str, Button] = {
			"regular": Button(0, 0, 0, 0, "Regular", font, "segment", key="1"),
			"split": Button(0, 0, 0, 0, "Split", font, "segment", key="2"),
			"merge": Button(0, 0, 0, 0, "Merge", font, "segment", key="3"),
		}
		self.menu_button = Button(0, 0, 0, 0, "Menu", font, key="Esc")
		self.help_button = Button(0, 0, 0, 0, "Help", font, key="H")
		self.pause_button = Button(0, 0, 0, 0, "Pause", font, key="P")
		self.end_match_button = Button(0, 0, 0, 0, "End Match", font, key="E")
		self.undo_button = Button(0, 0, 0, 0, "Undo", font, key="U")
		self.review_buttons = {
			"prev": Button(0, 0, 0, 0, "Prev", font, sign="previous"),
			"next": Button(0, 0, 0, 0, "Next", font, sign="next"),
		}
		self.dialog_buttons = {
			"new_game": Button(0, 0, 0, 0, "New Match", self.strong_font, "primary", key="N"),
			"review": Button(0, 0, 0, 0, "Review Board", self.font, key="P"),
			"menu": Button(0, 0, 0, 0, "Main Menu", self.font, key="Esc"),
		}

		self.match_recorded = False
		self.match_id: Optional[int] = None
		self.next_bot_turn_at_ms = pygame.time.get_ticks() + self.match_config.bot_delay_ms
		self.bot_search: Optional[_BotSearch] = None
		self.bot_failed = False
		self.analysis_paused = False
		self.analysis_cursor = 0
		self.analysis_snapshots: list[dict] = []
		self.analysis_live_snapshot: Optional[dict] = None

		self._say(self.MODE_PROMPTS["regular"])
		if self._active_side_is_bot():
			self._say_thinking()

		self.resize(screen)

	MODE_PROMPTS = {
		"regular": "Choose a piece to move.",
		"split": "Split: choose a piece that can reach two empty squares.",
		"merge": "Merge: choose a piece that is on more than one square.",
	}

	def _prepare_drawing(self) -> None:
		"""Load what the drawing methods need; the replay uses them too."""
		self.assets = get_asset_loader()
		self.assets.load_board(self.settings.board_name)
		self.assets.load_pieces(self.settings.piece_set)
		self.title_font = load_font(theme.TITLE)
		self.heading_font = load_font(theme.HEADING)
		self.strong_font = load_font(theme.STRONG)
		self.font = load_font(theme.BODY)
		self.small_font = load_font(theme.SMALL)
		self.mono_font = load_font(theme.MONO)
		self.help = HelpOverlay()  # stays closed in a replay
		self.hovered: Optional[Position] = None  # board square under the pointer
		self._last_draw: Optional[tuple[int, str]] = None  # (ticks, status) shown; None: draw at once
		self._clear_selection()
		self._show_events([])

	def _say(self, message: str, color: tuple[int, int, int] = theme.CHALK) -> None:
		"""Set the status line."""
		self.status_message = message
		self.status_color = color

	def _say_thinking(self) -> None:
		self._say(f"{self._player_label(self.engine.board.turn)} is thinking...")

	def _show_events(self, events: list[str]) -> None:
		"""Show what a move caused: the last lines as text, the observations on the board."""
		self.event_lines = events[-5:]  # the engine's own words
		self.notes = [note for note in map(wording.describe_event, events) if note]
		self.observed = wording.observations(events)
		self.observed_at = pygame.time.get_ticks()

	def _game_over(self) -> bool:
		return self.runner.match_finished or self.engine.board.winner is not None

	def _active_side_is_bot(self) -> bool:
		return (
			self.runner.current_controller.agent_identity.kind == "bot"
			and not self.runner.match_finished
		)

	def _allow_undo(self) -> bool:
		return self.match_config.mode == "human_vs_human" and self.engine.can_undo()

	def _undo_last_move(self) -> None:
		if not self.runner.undo_last_action():
			return
		self._clear_selection()
		self._say(f"Move taken back. {self.engine.board.turn.value.capitalize()} to move.")
		self._show_events([])

	def _player_label(self, color: Color) -> str:
		summary = self.runner.summary_for(color)
		return f"{summary.agent.name} ({color.value.capitalize()})"

	def _match_result(self):
		return self.runner.result

	def _schedule_next_bot_turn(self, *, immediate: bool = False) -> None:
		delay = 0 if immediate else self.match_config.bot_delay_ms
		self.next_bot_turn_at_ms = pygame.time.get_ticks() + delay

	def _set_board_from_snapshot(self, snapshot: dict) -> None:
		self.engine.board = deserialize_quantum_board(snapshot)
		self.engine.entanglement = EntanglementManager(self.engine.board)

	def _build_analysis_snapshots(self) -> list[dict]:
		if self.runner.action_records:
			snapshots = [self.initial_board_state]
			snapshots.extend(record.board_state for record in self.runner.action_records)
			return snapshots

		history = list(getattr(self.engine, "_history", []))
		snapshots = [serialize_quantum_board(board_state) for board_state in history]
		snapshots.append(serialize_quantum_board(self.engine.board))
		return snapshots

	def _toggle_analysis_pause(self) -> None:
		if self.analysis_paused:
			if self.analysis_live_snapshot is not None:
				self._set_board_from_snapshot(self.analysis_live_snapshot)
			self.analysis_paused = False
			self.analysis_cursor = 0
			self.analysis_snapshots = []
			self.analysis_live_snapshot = None
			self._show_events(self._events_of_ply(len(self.runner.action_records)))
			self._say("Resumed the match.")
			if self._game_over():
				self._set_result_feedback()
			elif self._active_side_is_bot():
				self._schedule_next_bot_turn(immediate=True)
			return

		snapshots = self._build_analysis_snapshots()
		if len(snapshots) <= 1:
			self._say("There is no move to review yet.", theme.DUST)
			return

		self.analysis_live_snapshot = serialize_quantum_board(self.engine.board)
		self.analysis_paused = True
		self.analysis_snapshots = snapshots
		self.analysis_cursor = len(snapshots) - 1
		self._clear_selection()
		if self._game_over():
			self._say("Left and Right step through the match. P returns to the result.")
		else:
			self._say("Match paused. Left and Right step through the moves, P resumes.")

	def _events_of_ply(self, ply: int) -> list[str]:
		records = self.runner.action_records
		return records[ply - 1].events if 0 < ply <= len(records) else []

	def _step_analysis_cursor(self, delta: int) -> None:
		if not self.analysis_paused or not self.analysis_snapshots:
			return
		new_cursor = max(0, min(len(self.analysis_snapshots) - 1, self.analysis_cursor + delta))
		if new_cursor == self.analysis_cursor:
			return
		self.analysis_cursor = new_cursor
		self._set_board_from_snapshot(self.analysis_snapshots[self.analysis_cursor])
		self._clear_selection()
		self._describe_ply()

	def _describe_ply(self) -> None:
		"""Set the status line and events for the ply at `analysis_cursor`."""
		self._show_events(self._events_of_ply(self.analysis_cursor))
		back = "P returns to the result." if self.runner.match_finished else "P resumes."
		self._say(f"Move {self.analysis_cursor} of {len(self.analysis_snapshots) - 1}. {back}")

	def _end_current_match(self) -> None:
		if self._game_over():
			return
		if self.analysis_paused:
			self._toggle_analysis_pause()
		if not self.engine.board.move_log:
			self._say("Play at least one move before you end the match.", theme.DUST)
			return
		self.runner.finalize_aborted()
		self._persist_runner_result_if_needed()
		self.bot_search = None

	def _result_reason(self) -> str:
		"""Say in one sentence how the match ended."""
		result = self._match_result()
		kind = result.result_type
		if result.winner is not None:
			reason = wording.WIN_REASONS.get(kind, kind.replace("_", " "))
			return f"{self._player_label(result.winner)} won by {reason}."
		if kind == "aborted":
			return "The bot failed, so there is no winner." if self.bot_failed else "Ended before there was a winner."
		return f"Draw: {wording.DRAW_REASONS.get(kind, kind.replace('_', ' '))}."

	def _set_result_feedback(self) -> None:
		result = self._match_result()
		if result is not None:
			self._say(self._result_reason(), theme.CHALK if result.winner is None else theme.YELLOW)

	def _persist_runner_result_if_needed(self, *, aborted: bool = False) -> None:
		if self.match_recorded:
			return
		if aborted and not self.runner.match_finished:
			if not self.engine.board.move_log:
				return
			result = self.runner.finalize_aborted()
		else:
			result = self.runner.result
			if result is None:
				return
		self.match_id = self.db.record_quantum_match(result)
		result.match_id = self.match_id
		self.match_recorded = True
		self._set_result_feedback()

	def finalize_before_exit(self) -> None:
		"""Persist unfinished tracked matches as aborted when leaving the screen."""
		if self.analysis_paused:
			self._toggle_analysis_pause()
		self._persist_runner_result_if_needed(aborted=True)
		self.bot_search = None

	def _maybe_finalize_runner_state(self) -> None:
		self.runner.refresh_state()
		if self.runner.match_finished:
			self._persist_runner_result_if_needed()

	def _commit_action(self, action: BotAction, *, prepared=None, decision=None):
		if _MOVE_DEBUG:
			_legal = is_legal_action(self.engine, action)
			print(f"[MOVE] {action.short_label()} | legal={_legal} | turn={self.engine.board.turn.value}")
		if prepared is not None:
			outcome = self.runner.accept_bot_turn(prepared, decision)
		else:
			outcome = self.runner.apply_action(action)
		if hasattr(outcome, "success"):
			self._set_outcome_feedback(outcome)
			if outcome.success:
				self._clear_selection()
				self.assets.play_sound("capture" if outcome.capture_succeeded else "move")
				self._persist_runner_result_if_needed()
				if not self._game_over() and self._active_side_is_bot() and not self.analysis_paused:
					self._schedule_next_bot_turn()
			return outcome

		self._persist_runner_result_if_needed()
		return outcome

	def _perform_bot_turn(self) -> None:
		if (
			not self._active_side_is_bot()
			or self._game_over()
			or self.analysis_paused
		):
			return

		search = self.bot_search
		if search is None and not _BotSearch.busy():  # one search at a time
			prepared = self.runner.prepare_bot_turn()
			if prepared is None:
				self._maybe_finalize_runner_state()
				return
			search = self.bot_search = _BotSearch(prepared)

		if search is None or search.thread.is_alive() or pygame.time.get_ticks() < self.next_bot_turn_at_ms:
			self._say_thinking()
			return

		self.bot_search = None
		if not self.runner.is_prepared_current(search.prepared):
			return  # the next frame searches the position as it is now
		if search.decision is None:
			self._abort_after_bot_error(search.error)
		elif self.runner.finalize_if_illegal(search.prepared, search.decision):
			self._persist_runner_result_if_needed()
		else:
			self._commit_action(search.decision.action, prepared=search.prepared, decision=search.decision)
			if not self._game_over() and self._active_side_is_bot():
				self._say_thinking()

	def _abort_after_bot_error(self, error: Optional[BaseException]) -> None:
		if error is not None:
			traceback.print_exception(error)
		self.bot_failed = True
		self.runner.finalize_aborted()
		# A match without a move is not stored, as when leaving the screen.
		self.match_recorded = not self.engine.board.move_log
		self._persist_runner_result_if_needed()
		self._say(f"Match aborted, the bot failed: {error!r}", theme.CORAL)

	def _clear_selection(self) -> None:
		self.selected_piece_id: Optional[str] = None
		self.selected_source: Optional[Position] = None
		self.split_first_target: Optional[Position] = None
		self.merge_second_source: Optional[Position] = None

	def _set_mode(self, mode: str) -> None:
		self.mode = mode
		self._clear_selection()
		self._say(self.MODE_PROMPTS[mode])

	def _set_outcome_feedback(self, outcome) -> None:
		if not outcome.success:
			self._say(outcome.message, theme.CORAL)
			return
		self._show_events(outcome.events)
		next_turn = f"{self.engine.board.turn.value.capitalize()} to move."
		if outcome.winner is not None:
			self._say(f"{outcome.winner.value.capitalize()} captured the king.", theme.YELLOW)
		elif outcome.capture_succeeded is True:
			self._say(f"Captured. {next_turn}")
		elif outcome.capture_succeeded is False:
			self._say(f"{wording.miss_reason(outcome.message)} {next_turn}")
		else:
			self._say(next_turn)

	def _get_turn_piece_at(self, square: Position):
		return self.engine.preferred_piece_on_square(square, color=self.engine.board.turn)

	def _get_piece_at(self, square: Position):
		return self.engine.preferred_piece_on_square(square)

	def _select(self, piece, square: Position, next_step: str) -> None:
		"""Choose a piece on one of its squares and say what comes next."""
		self.selected_piece_id = piece.piece_id
		self.selected_source = square
		self._say(f"{wording.piece_label(piece, square)}: {next_step}")

	def _say_whose_turn(self) -> None:
		self._say(f"Choose a {self.engine.board.turn.value.capitalize()} piece.", theme.DUST)

	def _handle_regular_click(self, square: Position) -> None:
		piece = self._get_turn_piece_at(square)
		if piece is not None:
			self._select(piece, square, "choose a marked square.")
			return
		if self.selected_piece_id is None or self.selected_source is None:
			self._say_whose_turn()
			return

		regular = self.engine.legal_regular_targets(self.selected_piece_id, self.selected_source)
		if square not in regular["moves"] and square not in regular["captures"]:
			self._say("This piece cannot move there. Choose a marked square.", theme.CORAL)
			return
		self._commit_action(BotAction(
			action_kind=ActionKind.REGULAR,
			piece_id=self.selected_piece_id,
			source=self.selected_source,
			target=square,
			is_capture=square in regular["captures"],
		))

	def _select_for_split(self, piece, square: Position) -> None:
		if self._can_split_from_source(piece.piece_id, square):
			self.split_first_target = None
			self._select(piece, square, "choose the first square.")
		else:
			self._say("This piece cannot reach two empty squares from here.", theme.CORAL)

	def _handle_split_click(self, square: Position) -> None:
		if self.selected_piece_id is None or self.selected_source is None:
			piece = self._get_turn_piece_at(square)
			if piece is None:
				self._say_whose_turn()
			else:
				self._select_for_split(piece, square)
			return

		# In both steps a legal target wins over the piece on it: a branch of an own piece may stand there.
		if self.split_first_target is None:
			if square in self._legal_split_first_targets(self.selected_piece_id, self.selected_source):
				self.split_first_target = square
				self._say("Now choose the second square.")
				return
			reselect = self._get_turn_piece_at(square)
			if reselect is not None:
				self._select_for_split(reselect, square)
				return
			self._say("A split cannot start there. Choose a marked square.", theme.CORAL)
			return

		if square == self.split_first_target:
			self.split_first_target = None
			self._say("First square cleared. Choose it again.", theme.DUST)
			return

		second_targets = self.engine.legal_split_second_targets(
			self.selected_piece_id,
			self.selected_source,
			self.split_first_target,
		)
		if square in second_targets:
			# The legal actions list both squares in alphabetical order; the runner rejects any other order.
			first, second = sorted((self.split_first_target, square), key=lambda p: p.to_algebraic())
			self._commit_action(BotAction(
				action_kind=ActionKind.SPLIT,
				piece_id=self.selected_piece_id,
				source=self.selected_source,
				target=first,
				secondary=second,
			))
			return

		reselect = self._get_turn_piece_at(square)
		if reselect is not None and reselect.piece_id != self.selected_piece_id:
			self._select_for_split(reselect, square)
			return
		self._say("The split cannot end there. Choose a marked square.", theme.CORAL)

	def _select_for_merge(self, piece, square: Position) -> None:
		if self.engine.legal_merge_second_sources(piece.piece_id, square):
			self._select(piece, square, "choose its other square.")
		else:
			self._say("This piece has no second square to merge with from here.", theme.CORAL)

	def _handle_merge_click(self, square: Position) -> None:
		if self.selected_piece_id is None or self.selected_source is None:
			piece = self._get_turn_piece_at(square)
			if piece is None:
				self._say_whose_turn()
			else:
				self._select_for_merge(piece, square)
			return

		if self.merge_second_source is None:
			reselect = self._get_turn_piece_at(square)
			if reselect is not None and reselect.piece_id != self.selected_piece_id:
				self._select_for_merge(reselect, square)
				return
			if square not in self.engine.legal_merge_second_sources(self.selected_piece_id, self.selected_source):
				self._say("Choose another marked square of the same piece.", theme.CORAL)
				return
			self.merge_second_source = square
			self._say("Now choose where the piece comes together.")
			return

		legal_targets = self.engine.legal_merge_targets(
			self.selected_piece_id,
			self.selected_source,
			self.merge_second_source,
		)
		if square not in legal_targets:
			self._say("The piece cannot come together there. Choose a marked square.", theme.CORAL)
			return

		# Same alphabetical order of the sources as in the legal actions.
		first_source, second_source = sorted(
			(self.selected_source, self.merge_second_source), key=lambda p: p.to_algebraic())
		self._commit_action(BotAction(
			action_kind=ActionKind.MERGE,
			piece_id=self.selected_piece_id,
			source=first_source,
			target=square,
			secondary=second_source,
		))

	def _handle_board_click(self, square: Position) -> None:
		if self._game_over():
			return
		if self.analysis_paused:
			self._say("The match is paused. P resumes it.", theme.DUST)
		elif self._active_side_is_bot():
			self._say_thinking()
		elif self.mode == "regular":
			self._handle_regular_click(square)
		elif self.mode == "split":
			self._handle_split_click(square)
		else:
			self._handle_merge_click(square)

	def _update_buttons(self) -> None:
		"""Bring every button in line with the match and the pointer."""
		game_over, paused = self._game_over(), self.analysis_paused
		busy = game_over or paused or self._active_side_is_bot()
		for mode, button in self.mode_buttons.items():
			button.variant = "segment_on" if mode == self.mode else "segment"
			button.disabled = busy
		self.undo_button.disabled = busy or not self._allow_undo()
		self.end_match_button.disabled = game_over
		self.pause_button.text = ("Result" if self.runner.match_finished else "Resume") if paused else "Pause"
		self.review_buttons["prev"].disabled = self.analysis_cursor == 0
		self.review_buttons["next"].disabled = self.analysis_cursor >= len(self.analysis_snapshots) - 1
		self.dialog_buttons["review"].disabled = not self.engine.board.move_log

		pointer = pygame.mouse.get_pos()
		dialog = self.help.open or self._winner_popup_message() is not None
		nowhere = (-1, -1)
		for button in (*self.mode_buttons.values(), *self.review_buttons.values(), self.menu_button, self.help_button,
				self.pause_button, self.end_match_button, self.undo_button):
			button.update(nowhere if dialog else pointer)
		for button in self.dialog_buttons.values():
			button.update(nowhere if self.help.open else pointer)
		self.help.close_button.update(pointer)
		self.hovered = None if dialog else self.view.position_at(pointer)

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		if events:
			self._last_draw = None
		# prepare_bot_turn checks a bot's position once; listing its moves every frame would starve the search.
		if not self.analysis_paused and not self._active_side_is_bot():
			self._maybe_finalize_runner_state()
		game_over = self._game_over()
		bot_turn = self._active_side_is_bot() and not self.analysis_paused
		self._update_buttons()

		for event in events:
			if self.help.open:
				self.help.handle(event)
				continue
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "menu"
				if is_help_key(event):
					self.help.open = True
					continue
				if event.key == pygame.K_p:
					self._toggle_analysis_pause()
					continue
				if self.analysis_paused:
					if event.key == pygame.K_LEFT:
						self._step_analysis_cursor(-1)
					elif event.key == pygame.K_RIGHT:
						self._step_analysis_cursor(1)
					continue
				if event.key == pygame.K_e:
					self._end_current_match()
					continue
				if game_over:
					if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_n):
						return "new_game"
					continue
				if event.key in (pygame.K_u, pygame.K_z) and self._allow_undo():
					self._undo_last_move()
				elif event.key == pygame.K_1:
					self._set_mode("regular")
				elif event.key == pygame.K_2:
					self._set_mode("split")
				elif event.key == pygame.K_3:
					self._set_mode("merge")

			elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				if self._winner_popup_message() is not None:
					if self.dialog_buttons["review"].is_clicked(event):
						self._toggle_analysis_pause()
					for answer in ("new_game", "menu"):
						if self.dialog_buttons[answer].is_clicked(event):
							return answer
				elif self.menu_button.is_clicked(event):
					return "menu"
				else:
					self._press(event)

		if not game_over and bot_turn:
			self._perform_bot_turn()

		return None

	def _press(self, event: pygame.event.Event) -> None:
		"""Act on a press beside the dialogs."""
		if self.help_button.is_clicked(event):
			self.help.open = True
		elif self.pause_button.is_clicked(event):
			self._toggle_analysis_pause()
		elif self.end_match_button.is_clicked(event):
			self._end_current_match()
		elif self.undo_button.is_clicked(event):
			self._undo_last_move()
		elif self.analysis_paused and self.review_buttons["prev"].is_clicked(event):
			self._step_analysis_cursor(-1)
		elif self.analysis_paused and self.review_buttons["next"].is_clicked(event):
			self._step_analysis_cursor(1)
		else:
			for mode, button in self.mode_buttons.items():
				if button.is_clicked(event):
					self._set_mode(mode)
					return
			square = self.view.position_at(event.pos)
			if square is not None:
				self._handle_board_click(square)

	def _left_panel_rect(self) -> pygame.Rect:
		"""The panel with both players and the piece in focus."""
		return self.layout.left

	def _right_panel_rect(self) -> pygame.Rect:
		"""The panel with the moves and what the last one caused."""
		return self.layout.right

	def _captured_pieces(self, captor: Color) -> list:
		"""Return eliminated opponent pieces, interpreted as captured by `captor`."""
		return [
			piece
			for piece in self.engine.board.pieces.values()
			if piece.color != captor and piece.is_eliminated()
		]

	def _legal_split_first_targets(self, piece_id: str, source: Position) -> list[Position]:
		"""Return first split destinations that still have a valid second destination."""
		candidates = self.engine.legal_split_targets(piece_id, source)
		second_target_fn = getattr(self.engine, "legal_split_second_targets", None)
		if second_target_fn is None:
			return candidates
		return [
			target
			for target in candidates
			if second_target_fn(piece_id, source, target)
		]

	def _can_split_from_source(self, piece_id: str, source: Position) -> bool:
		"""True only when this source has at least one valid split pair."""
		return bool(self._legal_split_first_targets(piece_id, source))

	def _legal_source_squares_for_mode(self) -> set[Position]:
		"""Return source squares that have at least one legal action for the active mode."""
		if self.analysis_paused or self._active_side_is_bot() or self._game_over():
			return set()
		legal_sources: set[Position] = set()
		for piece in self.engine.board.pieces.values():
			if piece.color != self.engine.board.turn or piece.is_eliminated():
				continue

			for source, probability in piece.branches.items():
				if probability <= QUANTUM_EPSILON:
					continue

				if self.mode == "regular":
					regular = self.engine.legal_regular_targets(piece.piece_id, source)
					if regular["moves"] or regular["captures"]:
						legal_sources.add(source)
				elif self.mode == "split":
					if self._can_split_from_source(piece.piece_id, source):
						legal_sources.add(source)
				else:
					if self.engine.legal_merge_second_sources(piece.piece_id, source):
						legal_sources.add(source)

		return legal_sources

	# (board, key, squares) of the last hint computation, which is too slow to repeat every frame.
	_hint_cache = None

	def _hint_source_squares(self) -> set[Position]:
		"""Return the hint squares, recomputed only when the position or screen state changes."""
		board = self.engine.board
		# Every committed action logs a move; undo, replay stepping and failed actions swap the board object.
		key = (
			len(board.move_log),
			self.mode,
			self.analysis_paused,
			self._active_side_is_bot(),
			self._game_over(),
		)
		cached = self._hint_cache
		if cached is None or cached[0] is not board or cached[1] != key:
			cached = self._hint_cache = (board, key, self._legal_source_squares_for_mode())
		return cached[2]

	# (board, key, marks) of the last target computation, cached like the hints.
	_target_cache = None

	def _target_marks(self) -> list[tuple[str, Position, tuple[int, int, int]]]:
		"""Return the mark, square and colour of every next step of the selected piece."""
		if self.selected_piece_id is None or self.selected_source is None:
			return []
		board, engine = self.engine.board, self.engine
		choice = (self.selected_piece_id, self.selected_source)
		key = (len(board.move_log), self.mode, *choice, self.split_first_target, self.merge_second_source)
		cached = self._target_cache
		if cached is not None and cached[0] is board and cached[1] == key:
			return cached[2]

		captures: list[Position] = []
		kind = "dot" if self.mode == "regular" else "half"
		if self.mode == "regular":
			regular = engine.legal_regular_targets(*choice)
			squares, captures = regular["moves"], regular["captures"]
		elif self.mode == "split":
			if self.split_first_target is None:
				squares = self._legal_split_first_targets(*choice)
			else:
				squares = engine.legal_split_second_targets(*choice, self.split_first_target)
		elif self.merge_second_source is None:
			squares = engine.legal_merge_second_sources(*choice)
		else:
			squares, kind = engine.legal_merge_targets(*choice, self.merge_second_source), "dot"
		marks = [(kind, square, theme.YELLOW) for square in squares]
		marks += [("target", square, theme.CORAL) for square in captures]
		self._target_cache = (board, key, marks)
		return marks

	def _focus(self) -> tuple[Optional[QuantumPiece], Optional[Position]]:
		"""Return the piece and square to explain: under the pointer, else the selected one."""
		if self.hovered is not None:
			piece = self._get_piece_at(self.hovered)
			if piece is not None:
				return piece, self.hovered
		piece = self.engine.board.get_piece(self.selected_piece_id) if self.selected_piece_id else None
		return (piece, self.selected_source) if piece is not None else (None, None)

	def _move_list(self) -> tuple[list[str], int]:
		"""Return the notation of every move and how many of them the board shows."""
		if self.analysis_paused and self.analysis_live_snapshot is not None:
			return self.analysis_live_snapshot["move_log"], self.analysis_cursor
		return self.engine.board.move_log, len(self.engine.board.move_log)

	def _draw_board(self) -> None:
		screen, view = self.screen, self.view
		moves, shown = self._move_list()
		view.draw_base(screen)
		if 0 < shown <= len(moves):
			view.wash(screen, wording.read_move(moves[shown - 1]).squares)
		sources = self._hint_source_squares()
		if self.selected_piece_id is None:
			for square in sources:
				view.mark(screen, "ticks", square)

		piece, square = self._focus()
		links = find_links(self.engine.board, piece, square) if piece is not None else None
		if links:
			for other in (*links.siblings, *([square] if links.siblings else [])):
				view.mark(screen, "ring", other, theme.BLUE)
			for _, other in links.entangled:
				view.mark(screen, "partner", other, theme.CHALK)
		for chosen in (self.selected_source, self.split_first_target, self.merge_second_source):
			if chosen is not None:
				view.mark(screen, "ring", chosen, theme.YELLOW)
		view.draw_pieces(screen, self.engine.board.pieces.values())
		if links:
			view.draw_links(screen, square, links)
		for kind, target, color in self._target_marks():
			view.mark(screen, kind, target, color)
		view.draw_observations(screen, self.observed, pygame.time.get_ticks() - self.observed_at)
		view.draw_coordinates(screen, self.small_font)

	def _draw_toolbar(self) -> None:
		draw_surface(self.screen, self.layout.bar, theme.SLATE)
		draw_tray(self.screen, list(self.mode_buttons.values()))
		for button in (*self.mode_buttons.values(), self.menu_button, self.help_button, self.pause_button,
				self.end_match_button, self.undo_button):
			button.draw(self.screen)

	def _draw_left_panel(self) -> None:
		"""Draw Black on top and White below, as on the board, with the piece in focus between them."""
		panel = self._left_panel_rect()
		draw_panel(self.screen, panel)
		height = 58 if self.layout.compact else 66
		black = pygame.Rect(panel.x, panel.y, panel.width, height)
		white = pygame.Rect(panel.x, panel.bottom - height, panel.width, height)
		for y in (black.bottom, white.top):
			pygame.draw.line(self.screen, theme.RAISED, (panel.x + theme.L, y), (panel.right - theme.L, y))
		taken = {color: self._captured_pieces(color) for color in Color}
		for color, area in ((Color.BLACK, black), (Color.WHITE, white)):
			worth = {side: sum(self.PIECE_WORTH.get(piece.piece_type, 0) for piece in taken[side]) for side in Color}
			self._draw_player(color, area, taken[color], 2 * worth[color] - sum(worth.values()))
		self._draw_focus(pygame.Rect(panel.x + theme.L, black.bottom + theme.S,
			panel.width - 2 * theme.L, white.top - black.bottom - 2 * theme.S))

	PIECE_WORTH = {PieceType.PAWN: 1, PieceType.KNIGHT: 3, PieceType.BISHOP: 3, PieceType.ROOK: 5, PieceType.QUEEN: 9}

	def _turn_note(self, color: Color) -> str:
		"""Say whether a side is to move."""
		if self._game_over() or self.engine.board.turn != color:
			return ""
		if self.analysis_paused or not self._active_side_is_bot():
			return "To move"
		return "Thinking" + "." * (pygame.time.get_ticks() // 400 % 4)

	def _draw_player(self, color: Color, area: pygame.Rect, taken: list, lead: int) -> None:
		"""Draw one side: name, whether it is to move, what it has captured."""
		note = self._turn_note(color)
		if note:
			pygame.draw.rect(self.screen, theme.YELLOW, (area.x, area.y + theme.M, 4, area.height - 2 * theme.M))
		x, y = area.x + theme.L, area.centery - 13
		self._draw_icon(PieceType.KING, color, pygame.Rect(x, y - 12, 24, 24))
		name, room = self._player_label(color), area.right - theme.S - x - 32
		if self.strong_font.size(name)[0] > room:
			name = clip_text(name.rpartition(" (")[0], self.strong_font, room)  # the king already shows the side
		draw_text(self.screen, self.strong_font, name, theme.CHALK, midleft=(x + 32, y))

		y, right = area.centery + 15, area.right - theme.M
		if note:
			# Placed by its longest form, so that the dots do not move it.
			left = right - self.small_font.size("Thinking..." if note.startswith("Thinking") else note)[0]
			draw_text(self.screen, self.small_font, note, theme.YELLOW, midleft=(left, y))
			right = left - theme.S
		counts: dict[PieceType, int] = {}
		for piece in sorted(taken, key=lambda piece: self.PIECE_WORTH.get(piece.piece_type, 99)):
			counts[piece.piece_type] = counts.get(piece.piece_type, 0) + 1
		for piece_type, count in counts.items():
			text = str(count) if count > 1 else ""
			width = 20 + (self.mono_font.size(text)[0] + 2 if text else 0)
			if x + width > right:
				return
			self._draw_icon(piece_type, taken[0].color, pygame.Rect(x, y - 10, 20, 20))
			if text:
				draw_text(self.screen, self.mono_font, text, theme.CHALK, midleft=(x + 22, y))
			x += width + theme.XS
		if lead > 0 and x + self.mono_font.size(f"+{lead}")[0] + 4 <= right:
			draw_text(self.screen, self.mono_font, f"+{lead}", theme.CHALK, midleft=(x + 4, y))

	def _draw_icon(self, piece_type: PieceType, color: Color, area: pygame.Rect) -> None:
		"""Draw a small piece on a light square, because black pieces vanish on the panel."""
		draw_surface(self.screen, area, theme.DUST)
		icon = self.assets.get_piece_sprite(piece_type, color, area.size)
		if icon:
			self.screen.blit(icon, area)

	def _focus_lines(self) -> list[str]:
		"""Describe the piece in focus, title first, or the whole position when there is none."""
		board = self.engine.board
		piece, square = self._focus()
		if piece is not None:
			lines = [wording.piece_label(piece, square)]
			others = [f"{other.to_algebraic()} ({wording.percent(chance)})" for other, chance in piece.branches.items()
				if other != square]
			if others:
				lines.append(f"Also on {', '.join(others)}")
			guests = [wording.piece_name(guest) for guest, _ in board.pieces_at(square) if guest is not piece]
			if guests:
				lines.append(f"Shares the square with {', '.join(guests)}")
			tied = [wording.piece_name(other) for other in partners(board, piece)]
			if tied:
				lines.append(f"Entangled with {', '.join(tied)}")
			if len(lines) == 1:
				lines.append("Nowhere else and not entangled")
			return lines

		lines = []
		for color in Color:
			chance = self.engine.king_existence_probability(color)
			if 0 < chance < 0.999:
				lines.append(f"The {color.value.capitalize()} King has a {wording.percent(chance)} chance of being on the board")
		split = sum(len(piece.branches) > 1 for piece in board.pieces.values())
		pairs = {frozenset((rule.trigger_piece_id, rule.affected_piece_id)) for rule in board.entanglement_rules}
		if split:
			lines.append(f"{split} {'piece is' if split == 1 else 'pieces are'} on several squares")
		if pairs:
			lines.append(f"{len(pairs)} {'pair is' if len(pairs) == 1 else 'pairs are'} entangled")
		if not lines:
			lines.append("Every piece is on one square")
		return ["Position", *lines, "Point at a piece to see where else it could be"]

	def _draw_focus(self, area: pygame.Rect) -> None:
		title, *lines = self._focus_lines()
		y = area.y
		for text, font, color, most in ((title, self.strong_font, theme.CHALK, 2),
				*((line, self.small_font, theme.DUST, 3) for line in lines)):
			for line in wrap_text(text, font, area.width, most):
				if y + font.get_height() > area.bottom:
					return
				draw_text(self.screen, font, line, color, topleft=(area.x, y))
				y += font.get_height()
			y += 2 if self.layout.compact else theme.XS

	def _draw_right_panel(self) -> None:
		panel = self._right_panel_rect()
		draw_panel(self.screen, panel)
		events_height = min(196, panel.height * 45 // 100)
		split = panel.bottom - events_height
		self._draw_moves(pygame.Rect(panel.x + theme.L, panel.y + 6, panel.width - 2 * theme.L, split - panel.y - theme.S))
		pygame.draw.line(self.screen, theme.RAISED, (panel.x + theme.L, split), (panel.right - theme.L, split))
		self._draw_events(pygame.Rect(panel.x + theme.L, split + 6, panel.width - 2 * theme.L, events_height - 6 - theme.XS))

	def _draw_moves(self, area: pygame.Rect) -> None:
		"""Draw the score sheet: one row per full move, the shown move filled."""
		moves, shown = self._move_list()
		number_width = 34
		cell_width = (area.width - number_width) // 2
		columns = [area.x + number_width + side * cell_width for side in range(2)]
		y = area.y
		if not self.layout.compact:
			draw_text(self.screen, self.strong_font, "Moves", theme.CHALK, topleft=(area.x, y))
			y += 26
		if not moves:
			draw_text(self.screen, self.small_font, "White begins.", theme.DUST, topleft=(area.x, y))
			return
		for x, name in zip(columns, ("White", "Black")):
			draw_text(self.screen, self.small_font, name, theme.DUST, topleft=(x + 6, y))
		y += 24
		step = 24
		visible = max(1, (area.bottom - y) // step)
		rows, current = (len(moves) + 1) // 2, max(0, shown - 1) // 2
		first = max(0, min(rows - visible, current - visible // 2))
		for row in range(first, min(rows, first + visible)):
			middle = y + (row - first) * step + step // 2
			draw_text(self.screen, self.mono_font, str(row + 1), theme.DUST, midleft=(area.x, middle))
			for side, notation in enumerate(moves[2 * row:2 * row + 2]):
				ply, cell = 2 * row + side + 1, pygame.Rect(columns[side], middle - step // 2, cell_width - 2, step)
				if ply == shown:
					draw_surface(self.screen, cell, theme.RAISED, theme.YELLOW)
				self._draw_move(wording.read_move(notation), cell, ply <= shown)

	def _draw_move(self, move: wording.Move, cell: pygame.Rect, played: bool) -> None:
		x = cell.x + 6
		if move.kind in ("split", "merge"):
			mark = sign(move.kind, 12, theme.BLUE if played else theme.DUST)
			self.screen.blit(mark, mark.get_rect(midleft=(x, cell.centery)))
			x += 16
		text = clip_text(move.text, self.mono_font, cell.right - 2 - x)
		draw_text(self.screen, self.mono_font, text, theme.CHALK if played else theme.DUST, midleft=(x, cell.centery))

	def _draw_events(self, area: pygame.Rect) -> None:
		"""Say what the shown move caused; when there is too much, the latest stays."""
		draw_text(self.screen, self.strong_font, "What happened", theme.CHALK, topleft=area.topleft)
		area = pygame.Rect(area.x, area.y + 27, area.width, area.height - 27)
		step = 22
		notes = self.notes or [("", "Observations and captures show up here.")]
		indent = 22 if any(mark for mark, _ in notes) else 0
		room = area.height // step
		blocks = [(mark, wrap_text(text, self.small_font, area.width - indent, 2)) for mark, text in notes]
		while len(blocks) > 1 and sum(len(lines) for _, lines in blocks) > room:
			blocks.pop(0)
		y = area.y
		for mark, lines in blocks:
			if mark:
				color = {"split": theme.BLUE, "merge": theme.BLUE, "capture": theme.CORAL, "absent": theme.CORAL}.get(mark, theme.CHALK)
				self.screen.blit(sign(mark, 14, color), (area.x, y + 4))
			for line in lines[:room]:
				draw_text(self.screen, self.small_font, line, theme.CHALK if self.notes else theme.DUST,
					topleft=(area.x + indent, y))
				y += step

	def _draw_status_bar(self) -> None:
		"""Draw the line that says what to do next, or what just went wrong."""
		strip = self.layout.strip
		draw_panel(self.screen, strip)
		room = strip.width - 2 * theme.L
		if self.analysis_paused:
			for button in self.review_buttons.values():
				button.draw(self.screen)
			room = self.review_buttons["prev"].rect.x - theme.L - strip.x - theme.L
		font, lines = self.font, [self.status_message]
		if font.size(self.status_message)[0] > room:
			font = self.small_font
			lines = wrap_text(self.status_message, font, room, 2)
		y = strip.centery - len(lines) * font.get_height() // 2
		for line in lines:
			draw_text(self.screen, font, line, self.status_color, topleft=(strip.x + theme.L, y))
			y += font.get_height()

	def _winner_popup_message(self) -> Optional[str]:
		"""Return the result once the match has ended, or None while no dialog belongs on the screen."""
		if self.analysis_paused:
			return None  # it would hide the reviewed board
		if self.bot_failed:
			return "Match aborted: the bot failed"
		result = self._match_result()
		if result is not None:
			if result.winner is None:
				return f"Draw by {result.result_type.replace('_', ' ')}"
			return (
				f"{self._player_label(result.winner)} won by "
				f"{result.result_type.replace('_', ' ')}"
			)
		if self.engine.board.winner == Color.WHITE:
			return "Player 1 (White) won"
		if self.engine.board.winner == Color.BLACK:
			return "Player 2 (Black) won"
		return None

	def _draw_winner_popup(self) -> None:
		"""Draw the dialog with the result, both sides' numbers and what to do next."""
		message = self._winner_popup_message()
		if message is None:
			return
		result = self._match_result()
		area, screen = self.dialog_rect, self.screen
		winner = result.winner if result is not None else self.engine.board.winner
		title = f"{winner.value.capitalize()} Wins" if winner else "Match Ended"
		if winner is None and result is not None and result.result_type != "aborted":
			title = "Draw"

		draw_scrim(screen)
		draw_surface(screen, area, theme.SLATE, theme.LINE)
		x, y, room = area.x + theme.XL, area.y + theme.L, area.width - 2 * theme.XL
		king = self.assets.get_piece_sprite(PieceType.KING, winner, (52, 52)) if winner else None
		if king:
			screen.blit(king, (area.right - theme.XL - 52, y))
		draw_text(screen, self.title_font, title, theme.CHALK, topleft=(x, y))
		y += 52
		for line in wrap_text(self._result_reason() if result is not None else message, self.font, room, 2):
			draw_text(screen, self.font, line, theme.CHALK, topleft=(x, y))
			y += 25
		if result is not None:
			y = area.y + theme.L + 52 + 50 + theme.S
			columns = (x + room * 50 // 100, x + room * 76 // 100)
			white, black = result.white_summary, result.black_summary
			rows = (
				("", "White", "Black"),
				("Moves made", *(str(side.actions_total) for side in (white, black))),
				("Captures that worked", *(f"{side.capture_successes} of {side.capture_attempts}" for side in (white, black))),
				("Thinking time per move", *(f"{side.average_decision_time_ms:.0f} ms" for side in (white, black))),
				("Choices per move", *(f"{side.average_legal_actions:.1f}" for side in (white, black))),
				("Squares held on average", *(f"{side.average_live_branches:.1f}" for side in (white, black))),
			)
			for index, (name, *values) in enumerate(rows):
				draw_text(screen, self.small_font, name, theme.DUST, topleft=(x, y))
				for column, value in zip(columns, values):
					font, color = (self.mono_font, theme.CHALK) if index else (self.small_font, theme.DUST)
					draw_text(screen, font, value, color, midleft=(column, y + 11))
				y += 23
			draw_text(screen, self.small_font, f"Random seed {result.seed}", theme.DUST, topleft=(x, y + theme.XS))
		for button in self.dialog_buttons.values():
			button.draw(screen)

	def draw(self) -> None:
		now = pygame.time.get_ticks()
		if (
			self._last_draw is not None
			and self.bot_search is not None
			and self.bot_search.thread.is_alive()
			and self._last_draw[1] == self.status_message
			and now - self._last_draw[0] < BOT_SEARCH_REDRAW_MS
		):
			return  # the surface still holds the last picture
		self._last_draw = (now, self.status_message)
		draw_app_background(self.screen)
		self._draw_toolbar()
		self._draw_left_panel()
		self._draw_right_panel()
		self._draw_board()
		self._draw_status_bar()
		self._draw_winner_popup()
		if self.help.open:
			self.help.draw(self.screen)

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		self._last_draw = None
		self.layout = match_layout(*screen.get_size())
		self.board_offset_x, self.board_offset_y = self.layout.board.topleft
		self.board_size = self.layout.board.width
		self.square_size = self.board_size // 8
		self.view = BoardView(*self.layout.board.topleft, self.square_size, self.assets)
		self._place_buttons()

	def _place_buttons(self) -> None:
		bar, compact = self.layout.bar, self.layout.compact
		y, height = bar.y + 6, bar.height - 12
		x = bar.x + theme.M
		for button, width in ((self.menu_button, 86 if compact else 96), (self.help_button, 72 if compact else 80)):
			button.rect = pygame.Rect(x, y, width, height)
			x += width + theme.S
		right = bar.right - theme.M
		for button, width in (
			(self.undo_button, 72 if compact else 170),
			(self.end_match_button, 108 if compact else 126),
			(self.pause_button, 88 if compact else 104),
		):
			button.rect = pygame.Rect(right - width, y, width, height)
			right -= width + theme.S
		x = max(x + theme.S, 0 if compact else self.board_offset_x + 3)
		width = min(116, (right - theme.S - x) // 3)
		for index, button in enumerate(self.mode_buttons.values()):
			button.rect = pygame.Rect(x + index * width, y, width, height)

		strip = self.layout.strip
		for index, button in enumerate(self.review_buttons.values()):
			button.rect = pygame.Rect(strip.right - theme.M - 88 - (1 - index) * 96, strip.centery - 19, 88, 38)

		window = self.screen.get_rect()
		self.dialog_rect = pygame.Rect(0, 0, min(560, window.width - 2 * theme.XXL), 388)
		self.dialog_rect.center = window.center
		x, room = self.dialog_rect.x + theme.XL, self.dialog_rect.width - 2 * theme.XL - 2 * theme.S
		for button, share in zip(self.dialog_buttons.values(), (34, 35, 31)):
			width = room * share // 100
			button.rect = pygame.Rect(x, self.dialog_rect.bottom - theme.L - 48, width, 48)
			x += width + theme.S
		self.help.resize(self.screen)


class QuantumReplayScreen(QuantumGameScreen):
	"""Step through a stored quantum match with the drawing and analysis stepping of the match screen.

	It does not call the parent's __init__: a replay has no runner, bot or thread, and writes nothing.
	Stored positions are shown as they are, without any rule check.
	"""

	REPLAY_HINT = "Left/Right Step  •  Esc Back"

	def __init__(self, screen: pygame.Surface, match_id: int, settings: Optional[AppSettings] = None):
		from backend.quantum import QuantumChessEngine

		self.settings = settings or AppSettings()
		self.match_id = match_id
		self.engine = QuantumChessEngine()
		self.runner = None
		self.bot_search = None
		self.bot_failed = False
		self._prepare_drawing()

		self.mode = "replay"
		self.mode_buttons = _transport(self.small_font)
		# The match screen's buttons do not exist here.
		self.undo_button = Button(0, 0, 0, 0, "", self.small_font)
		self.end_match_button = Button(0, 0, 0, 0, "", self.small_font)

		self._load(match_id)
		self.analysis_paused = True
		self.analysis_live_snapshot = None
		self.analysis_cursor = 0
		self._set_board_from_snapshot(self.analysis_snapshots[0])
		self._describe_ply()
		self.resize(screen)

	def _load(self, match_id: int) -> None:
		"""Read the match; `analysis_snapshots` gets one stored position per ply, ply 0 first."""
		self.match: Optional[dict] = None
		self.rows: dict = {}
		self.load_error: Optional[str] = None
		try:
			db = get_database()
			found = db.get_recent_quantum_matches(limit=1, match_id=match_id)
			if found:
				for row in db.get_quantum_match_actions(match_id):
					if row["ply_number"] in self.rows:
						row["board_state_json"] = None  # two rows for one ply: show neither as the right one
					self.rows[row["ply_number"]] = row
				plies = range(1, max([found[0]["total_plies"], *self.rows]) + 1)
				self.match = found[0]
			else:
				self.load_error = f"Match #{match_id} is no longer stored."
		except (sqlite3.Error, TypeError) as error:  # TypeError: a ply count or number that is no integer
			traceback.print_exception(error)
			self.load_error = f"Match #{match_id} cannot be read: the stored data is damaged."

		if self.match is None:
			self.analysis_snapshots = [{}]  # an empty board
			self.names = {color: color.value.capitalize() for color in Color}
			self.subtitle = "Stored match replay"
			self.notations: list[str] = []
			return
		# Only the positions after each ply are stored; a ply without a row reads as None.
		self.analysis_snapshots = [serialize_quantum_board(QuantumBoard())]
		self.analysis_snapshots += [self.rows.get(ply, {}).get("board_state_json") for ply in plies]
		self.notations = [str(self.rows.get(ply, {}).get("notation", "not stored")) for ply in plies]
		self.names = {color: self.match[f"{color.value}_name"] or "Unknown player" for color in Color}
		self.subtitle = "  •  ".join(
			f"{color.value.capitalize()}: {PastRecordsScreen._agent_label(self.match, color.value)}"
			for color in Color
		)

	def _set_board_from_snapshot(self, snapshot) -> None:
		"""Show a stored position; one that cannot be read leaves the board empty."""
		try:
			super()._set_board_from_snapshot(snapshot)
			# Damaged JSON of the right type can still load as nothing on the board or as impossible numbers.
			chances = [chance for piece in self.engine.board.pieces.values() for chance in piece.branches.values()]
			self.position_readable = bool(chances) and all(0 <= chance <= 1.001 for chance in chances)
		except (AttributeError, LookupError, OverflowError, TypeError, ValueError):
			self.position_readable = False
		if not self.position_readable:
			super()._set_board_from_snapshot({})

	def _describe_ply(self) -> None:
		"""Set the status line, events and buttons for the ply at `analysis_cursor`."""
		ply, last = self.analysis_cursor, len(self.analysis_snapshots) - 1
		for name in ("first", "prev"):
			self.mode_buttons[name].disabled = ply == 0
		for name in ("next", "last"):
			self.mode_buttons[name].disabled = ply == last
		self._show_events([])
		if self.load_error:
			self._say(self.load_error, theme.CORAL)
			return

		parts = [f"Ply {ply}/{last}"]
		if ply == last:
			parts.append(": ".join(filter(None, PastRecordsScreen._match_outcome(self.match))))
		row = self.rows.get(ply) if ply else None
		problem = None
		if ply == 0:
			parts.append("starting position")
		elif row is None:
			problem = "this ply is not stored"
		else:
			parts.append(f"{str(row['color']).capitalize()}: {row['notation']}")
			events = row["events_json"]
			events_readable = isinstance(events, list) and all(isinstance(event, str) for event in events)
			if events_readable:
				self._show_events(events)
			if not self.position_readable:
				problem = "stored position is unreadable"
			elif not events_readable or row["source_squares"] is None or row["target_squares"] is None:
				problem = "some stored details are damaged"

		self._say(" • ".join(parts + ([problem] if problem else [])), theme.CORAL if problem else theme.CHALK)

	def _player_label(self, color: Color) -> str:
		return f"{self.names[color]} ({color.value.capitalize()})"

	def _game_over(self) -> bool:
		return self.engine.board.winner is not None

	def _active_side_is_bot(self) -> bool:
		return False  # nobody plays in a replay

	def _hint_source_squares(self) -> set[Position]:
		return set()  # nothing in a replay can be moved

	def _winner_popup_message(self) -> Optional[str]:
		return None  # the result is in the status line; a dialog would hide the board

	def _move_list(self) -> tuple[list[str], int]:
		return self.notations, self.analysis_cursor

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		mouse_pos = pygame.mouse.get_pos()
		self.hovered = self.view.position_at(mouse_pos)
		for button in self.mode_buttons.values():
			button.update(mouse_pos)
		steps = {"first": -len(self.analysis_snapshots), "prev": -1, "next": 1, "last": len(self.analysis_snapshots)}
		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "past_records"
				if event.key == pygame.K_LEFT:
					self._step_analysis_cursor(-1)
				elif event.key == pygame.K_RIGHT:
					self._step_analysis_cursor(1)
			elif self.mode_buttons["back"].is_clicked(event):
				return "past_records"
			else:
				for name, step in steps.items():
					if self.mode_buttons[name].is_clicked(event):
						self._step_analysis_cursor(step)
						break
		return None

	def _place_buttons(self) -> None:
		self.progress_rect = _place_transport(self.layout.bar, self.mode_buttons)

	def _draw_toolbar(self) -> None:
		ply, last = self.analysis_cursor, len(self.analysis_snapshots) - 1
		_draw_transport(self.screen, self.layout.bar, self.mode_buttons, self.progress_rect, self.mono_font,
			f"{ply}/{last}", ply, last)

	def _draw_focus(self, area: pygame.Rect) -> None:
		"""Add the shown move as it is stored below the piece in focus."""
		if 0 < self.analysis_cursor <= len(self.notations):
			stored = f"{self.analysis_cursor}. {self.notations[self.analysis_cursor - 1]}"
			left = draw_text(self.screen, self.small_font, "Stored as", theme.DUST, bottomleft=area.bottomleft).right + theme.S
			draw_text(self.screen, self.mono_font, clip_text(stored, self.mono_font, area.right - left), theme.CHALK,
				bottomleft=(left, area.bottom - 2))
			area = pygame.Rect(area.x, area.y, area.width, area.height - 26)
		super()._draw_focus(area)

	def _draw_status_bar(self) -> None:
		strip = self.layout.strip
		draw_panel(self.screen, strip)
		x, room = strip.x + theme.L, strip.width - 2 * theme.L
		draw_text(self.screen, self.font, clip_text(self.status_message, self.font, room), self.status_color,
			bottomleft=(x, strip.centery + 1))
		hint = draw_text(self.screen, self.small_font, self.REPLAY_HINT, theme.DUST, topright=(strip.right - theme.L, strip.centery + 1))
		text = clip_text(self.subtitle, self.small_font, hint.x - theme.L - x)
		draw_text(self.screen, self.small_font, text, theme.DUST, topleft=(x, strip.centery + 1))


def run_pygame_app() -> None:
	"""Main application entry point."""
	pygame.init()

	# Start with a reasonable default size (not fullscreen)
	default_width = 1280
	default_height = 720
	min_width = 800
	min_height = 600

	# Create resizable window with multiple flags for better compatibility
	flags = pygame.RESIZABLE | pygame.DOUBLEBUF
	screen = pygame.display.set_mode((default_width, default_height), flags)
	pygame.display.set_caption("Quantum Chess")

	# Let SDL enforce minimum size so we can resize live without manual debounce.
	if hasattr(pygame.display, "set_window_minimum_size"):
		try:
			pygame.display.set_window_minimum_size(min_width, min_height)
		except pygame.error:
			pass

	# Print debugging information
	print(f"Window initialized: {default_width}x{default_height}")
	print(f"Pygame version: {pygame.version.ver}")
	print(f"SDL version: {pygame.version.SDL}")
	print("\nControls:")
	print("  - Drag window edges/corners to resize")
	print("  - Press F11 to toggle fullscreen")
	print("  - Window should be resizable\n")

	# Verify window properties
	info = pygame.display.Info()
	print(f"Display info: {info.current_w}x{info.current_h}")

	clock = pygame.time.Clock()

	# Shared application settings (used by game/replay/settings screens).
	app_settings = AppSettings.load(SETTINGS_PATH)
	available_boards = get_asset_loader().list_available_boards()
	available_piece_sets = get_asset_loader().list_available_piece_sets()
	if available_boards and app_settings.board_name not in available_boards:
		app_settings.board_name = available_boards[0]
	if available_piece_sets and app_settings.piece_set not in available_piece_sets:
		app_settings.piece_set = available_piece_sets[0]

	# Game state
	current_screen = 'menu'
	menu = MainMenu(screen, app_settings)
	settings_screen = None
	setup_screen = None
	game = None
	past_records_screen = None
	replay_screen = None

	def resize_active_screen() -> None:
		"""Resize whichever screen is currently active."""
		nonlocal screen
		if current_screen == 'menu' and menu:
			menu.resize(screen)
		elif current_screen == 'setup' and setup_screen:
			setup_screen.resize(screen)
		elif current_screen == 'settings' and settings_screen:
			settings_screen.resize(screen)
		elif current_screen == 'game' and game:
			game.resize(screen)
		elif current_screen == 'past_records' and past_records_screen:
			past_records_screen.resize(screen)
		elif current_screen == 'replay' and replay_screen:
			replay_screen.resize(screen)

	running = True
	is_fullscreen = False
	resize_event_types = {pygame.VIDEORESIZE}
	if hasattr(pygame, "WINDOWRESIZED"):
		resize_event_types.add(pygame.WINDOWRESIZED)
	if hasattr(pygame, "WINDOWSIZECHANGED"):
		resize_event_types.add(pygame.WINDOWSIZECHANGED)

	while running:
		events = pygame.event.get()
		resize_requested = False

		for event in events:
			if event.type == pygame.QUIT:
				if current_screen == 'game' and game:
					game.finalize_before_exit()
				running = False
			elif event.type == pygame.KEYDOWN:
				# F11 to toggle fullscreen
				if event.key == pygame.K_F11:
					is_fullscreen = not is_fullscreen
					if is_fullscreen:
						screen = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
						print("Switched to fullscreen mode (F11 to exit)")
					else:
						screen = pygame.display.set_mode((default_width, default_height), pygame.RESIZABLE | pygame.DOUBLEBUF)
						print("Switched to windowed mode (F11 for fullscreen)")

					resize_active_screen()

			elif (event.type in resize_event_types) and not is_fullscreen:
				resize_requested = True

		# Apply live resize once per frame.
		if resize_requested and not is_fullscreen:
			latest_surface = pygame.display.get_surface()
			if latest_surface is not None:
				screen = latest_surface

			current_width, current_height = screen.get_size()
			if current_width < min_width or current_height < min_height:
				clamped_size = (max(current_width, min_width), max(current_height, min_height))
				screen = pygame.display.set_mode(clamped_size, flags)

			resize_active_screen()

		# Handle current screen
		shown_screen = current_screen
		if current_screen == 'menu':
			action = menu.handle_events(events)
			if action == 'new_game':
				current_screen = 'setup'
				setup_screen = GameSetupScreen(screen, app_settings)
			elif action == 'past_records':
				current_screen = 'past_records'
				past_records_screen = PastRecordsScreen(screen)
			elif action == 'settings':
				current_screen = 'settings'
				settings_screen = SettingsScreen(screen, app_settings)
			elif action == 'quit':
				running = False
			menu.draw()

		elif current_screen == 'setup':
			if setup_screen:
				action = setup_screen.handle_events(events)
				if action == 'menu':
					current_screen = 'menu'
					setup_screen = None
				elif isinstance(action, MatchConfig):
					if (
						action.white_controller_key == "simple_minimax_v1"
						or action.black_controller_key == "simple_minimax_v1"
					):
						print("SimpleMinimaxBot activated")
					current_screen = 'game'
					game = QuantumGameScreen(screen, app_settings, action)
					setup_screen = None
				if setup_screen:
					setup_screen.draw()

		elif current_screen == 'settings':
			if settings_screen:
				action = settings_screen.handle_events(events)
				if action == 'menu':
					current_screen = 'menu'
					settings_screen = None
				if settings_screen:
					settings_screen.draw()

		elif current_screen == 'past_records':
			if past_records_screen:
				action = past_records_screen.handle_events(events)
				if action == 'menu':
					current_screen = 'menu'
					past_records_screen = None
				elif action and action.startswith(('replay:', 'qreplay:')):
					kind, record_id = action.split(':')
					current_screen = 'replay'
					replay_class = QuantumReplayScreen if kind == 'qreplay' else GameReplayScreen
					replay_screen = replay_class(screen, int(record_id), app_settings)

				if past_records_screen:  # Only draw if screen still exists
					past_records_screen.draw()

		elif current_screen == 'replay':
			if replay_screen:
				action = replay_screen.handle_events(events)
				if action == 'past_records':
					current_screen = 'past_records'
					# Reload to refresh data, on the list the replay was opened from.
					view = "quantum" if isinstance(replay_screen, QuantumReplayScreen) else "classical"
					past_records_screen = PastRecordsScreen(screen, view=view)
					replay_screen = None

				if replay_screen:  # Only draw if screen still exists
					replay_screen.draw()

		elif current_screen == 'game':
			if game:
				action = game.handle_events(events)
				if action == 'menu':
					game.finalize_before_exit()
					current_screen = 'menu'
					game = None  # Clear game state
				elif action == 'new_game':
					current_screen = 'setup'
					setup_screen = GameSetupScreen(screen, app_settings)
					game = None

				if game:  # Only draw if game still exists
					game.draw()

		if current_screen == 'menu' and shown_screen != 'menu':
			menu.resize(screen)  # the window, board theme or piece set may have changed meanwhile

		pygame.display.flip()
		clock.tick(60)

	pygame.quit()
