import pygame
from typing import Optional
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
import json
from backend.ai import (
	ActionKind,
	BotAction,
	CONTROLLER_ORDER,
	MatchConfig,
	SimulationRunner,
	apply_action as apply_ai_action,
	controller_label,
	is_legal_action,
)
from backend.state import PieceType, Color, Position
from backend.quantum.constants import EPSILON as QUANTUM_EPSILON
from backend.quantum.entanglement import EntanglementManager
from backend.engine import ChessEngine
from backend.replay_state import deserialize_quantum_board, serialize_quantum_board
from backend.database import get_database
from frontend.assets import get_asset_loader
import time

_MOVE_DEBUG = False  # set True to print move/legality traces for validation debugging

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "settings.json"

FONT_FILE_CANDIDATES = (
	Path("/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf"),
)
FONT_NAME_CANDIDATES = (
	"JetBrainsMono Nerd Font Mono",
	"JetBrainsMono Nerd Font",
	"JetBrainsMono NF",
	"JetBrains Mono",
)


@lru_cache(maxsize=32)
def load_font(size: int) -> pygame.font.Font:
	"""Load JetBrains Mono Nerd Font, fallback to default if not available."""
	for font_path in FONT_FILE_CANDIDATES:
		if not font_path.exists():
			continue
		try:
			return pygame.font.Font(str(font_path), size)
		except Exception:
			continue

	for font_name in FONT_NAME_CANDIDATES:
		try:
			font = pygame.font.SysFont(font_name, size)
		except Exception:
			continue
		try:
			if "jetbrains" in font.get_name().lower():
				return font
		except Exception:
			pass

	# Fallback to default
	return pygame.font.Font(None, size)


UI_BG_TOP = (28, 35, 47)
UI_BG_BOTTOM = (18, 24, 34)
UI_PANEL_FILL = (40, 49, 62)
UI_PANEL_BORDER = (100, 114, 132)
UI_TEXT_PRIMARY = (236, 240, 246)
UI_TEXT_MUTED = (181, 191, 206)


def _lerp_color(color_a: tuple[int, int, int], color_b: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
	"""Linearly interpolate between two RGB colors."""
	return tuple(
		int(color_a[i] + (color_b[i] - color_a[i]) * factor)
		for i in range(3)
	)


def _shade_color(color: tuple[int, int, int], delta: int) -> tuple[int, int, int]:
	"""Shift RGB values by delta while keeping them in valid range."""
	return tuple(
		max(0, min(255, channel + delta))
		for channel in color
	)


@lru_cache(maxsize=12)
def _build_background_surface(width: int, height: int) -> pygame.Surface:
	"""Build a cached soft gradient background."""
	surface = pygame.Surface((width, height))
	height_denom = max(1, height - 1)
	
	for y in range(height):
		t = y / height_denom
		color = _lerp_color(UI_BG_TOP, UI_BG_BOTTOM, t)
		pygame.draw.line(surface, color, (0, y), (width, y))

	return surface


def draw_app_background(screen: pygame.Surface) -> None:
	"""Draw the shared app background with a rich gradient texture."""
	width, height = screen.get_size()
	screen.blit(_build_background_surface(width, height), (0, 0))


@lru_cache(maxsize=24)
def _build_panel_surfaces(
	width: int,
	height: int,
	fill_color: tuple[int, int, int],
	radius: int,
) -> tuple[pygame.Surface, pygame.Surface]:
	"""Build a panel's cached shadow and body; callers must only blit them."""
	shadow_surface = pygame.Surface((width + 6, height + 6), pygame.SRCALPHA)
	pygame.draw.rect(
		shadow_surface,
		(0, 0, 0, 72),
		pygame.Rect(0, 0, width + 2, height + 2),
		border_radius=radius + 1,
	)

	panel_surface = pygame.Surface((width, height), pygame.SRCALPHA)
	top_color = _shade_color(fill_color, 8)
	bottom_color = _shade_color(fill_color, -6)
	height_denom = max(1, height - 1)
	for y in range(height):
		color = _lerp_color(top_color, bottom_color, y / height_denom)
		pygame.draw.line(panel_surface, color, (0, y), (width, y))

	pygame.draw.rect(
		panel_surface,
		(255, 255, 255, 14),
		pygame.Rect(1, 1, width - 2, max(6, height // 8)),
		border_radius=max(4, radius - 4),
	)
	return shadow_surface, panel_surface


def draw_panel(
	screen: pygame.Surface,
	rect: pygame.Rect,
	fill_color: tuple[int, int, int] = UI_PANEL_FILL,
	border_color: tuple[int, int, int] = UI_PANEL_BORDER,
	radius: int = 12,
) -> None:
	"""Draw a rounded panel with subtle depth and clean contrast."""
	if rect.width <= 0 or rect.height <= 0:
		return

	shadow_surface, panel_surface = _build_panel_surfaces(rect.width, rect.height, tuple(fill_color), radius)
	screen.blit(shadow_surface, (rect.x + 2, rect.y + 3))
	screen.blit(panel_surface, rect.topleft)
	pygame.draw.rect(screen, border_color, rect, width=2, border_radius=radius)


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


class Button:
	"""Simple clickable button with hover effects."""
	
	def __init__(self, x: int, y: int, width: int, height: int, text: str, font: pygame.font.Font):
		self.rect = pygame.Rect(x, y, width, height)
		self.text = text
		self.font = font
		self.hovered = False
		self.disabled = False
		self.base_color = (60, 78, 100)
		self.hover_color = (72, 91, 115)
		self.disabled_color = (52, 60, 72)
		self.base_border_color = (122, 138, 158)
		self.hover_border_color = (144, 162, 186)
		self.disabled_border_color = (93, 103, 117)
		self.text_color = UI_TEXT_PRIMARY
		self.disabled_text_color = (149, 160, 175)
		
	def draw(self, screen: pygame.Surface) -> None:
		"""Draw the button on screen."""
		if self.disabled:
			color = self.disabled_color
			border_color = self.disabled_border_color
			text_color = self.disabled_text_color
		else:
			color = self.hover_color if self.hovered else self.base_color
			border_color = self.hover_border_color if self.hovered else self.base_border_color
			text_color = self.text_color
		
		shadow = pygame.Surface((self.rect.width + 5, self.rect.height + 6), pygame.SRCALPHA)
		pygame.draw.rect(
			shadow,
			(0, 0, 0, 66 if not self.disabled else 44),
			pygame.Rect(0, 0, self.rect.width + 1, self.rect.height + 2),
			border_radius=10,
		)
		screen.blit(shadow, (self.rect.x + 1, self.rect.y + 2))

		button_surface = pygame.Surface((self.rect.width, self.rect.height), pygame.SRCALPHA)
		top_color = _shade_color(color, 8)
		bottom_color = _shade_color(color, -5)
		height_denom = max(1, self.rect.height - 1)
		for y in range(self.rect.height):
			row_color = _lerp_color(top_color, bottom_color, y / height_denom)
			pygame.draw.line(button_surface, row_color, (0, y), (self.rect.width, y))

		pygame.draw.rect(
			button_surface,
			(255, 255, 255, 14),
			pygame.Rect(2, 2, self.rect.width - 4, max(5, self.rect.height // 5)),
			border_radius=7,
		)
		screen.blit(button_surface, self.rect.topleft)

		pygame.draw.rect(screen, border_color, self.rect, width=2, border_radius=9)

		text_surface = self.font.render(self.text, True, text_color)
		text_rect = text_surface.get_rect(center=self.rect.center)
		screen.blit(text_surface, text_rect)
	
	def update(self, mouse_pos: tuple[int, int]) -> None:
		"""Update hover state based on mouse position."""
		if not self.disabled:
			self.hovered = self.rect.collidepoint(mouse_pos)
		else:
			self.hovered = False
	
	def is_clicked(self, event: pygame.event.Event) -> bool:
		"""Check if this event is a left press on the button."""
		if self.disabled or event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
			return False
		return self.rect.collidepoint(event.pos)


class PromotionDialog:
	"""Dialog for pawn promotion piece selection."""
	
	def __init__(self, screen: pygame.Surface, color: Color, assets):
		self.screen = screen
		self.color = color
		self.assets = assets
		self.font = load_font(22)
		
		# Dialog dimensions
		self.width = 400
		self.height = 200
		self.x = (screen.get_width() - self.width) // 2
		self.y = (screen.get_height() - self.height) // 2
		
		# Piece options
		self.piece_types = [PieceType.QUEEN, PieceType.ROOK, PieceType.BISHOP, PieceType.KNIGHT]
		self.piece_rects = []
		
		# Create piece selection areas
		piece_size = 80
		spacing = 20
		start_x = self.x + (self.width - (piece_size * 4 + spacing * 3)) // 2
		start_y = self.y + 60
		
		for i in range(4):
			rect = pygame.Rect(start_x + i * (piece_size + spacing), start_y, piece_size, piece_size)
			self.piece_rects.append(rect)
		
		self.hovered_index = -1
	
	def handle_event(self, event: pygame.event.Event) -> Optional[PieceType]:
		"""Handle dialog events, return selected piece type or None."""
		if event.type == pygame.MOUSEMOTION:
			mouse_pos = event.pos
			self.hovered_index = -1
			for i, rect in enumerate(self.piece_rects):
				if rect.collidepoint(mouse_pos):
					self.hovered_index = i
					break
		
		elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
			mouse_pos = event.pos
			for i, rect in enumerate(self.piece_rects):
				if rect.collidepoint(mouse_pos):
					return self.piece_types[i]
		
		return None

	def draw(self) -> None:
		"""Draw the promotion dialog."""
		# Semi-transparent overlay
		overlay = pygame.Surface((self.screen.get_width(), self.screen.get_height()), pygame.SRCALPHA)
		overlay.fill((5, 8, 14, 190))
		self.screen.blit(overlay, (0, 0))
		
		# Dialog background
		dialog_rect = pygame.Rect(self.x, self.y, self.width, self.height)
		draw_panel(self.screen, dialog_rect, fill_color=(31, 40, 57), border_color=(102, 124, 154), radius=14)
		
		# Title
		title_text = self.font.render("Choose Promotion Piece", True, (225, 236, 248))
		title_rect = title_text.get_rect(centerx=self.x + self.width // 2, top=self.y + 20)
		self.screen.blit(title_text, title_rect)
		
		# Draw piece options
		for i, (piece_type, rect) in enumerate(zip(self.piece_types, self.piece_rects)):
			# Highlight if hovered
			if i == self.hovered_index:
				highlight = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
				highlight.fill((98, 178, 214, 120))
				self.screen.blit(highlight, rect)
			
			# Draw piece sprite
			sprite = self.assets.get_piece_sprite(piece_type, self.color, (rect.width, rect.height))
			if sprite:
				self.screen.blit(sprite, rect)
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the promotion dialog when window dimensions change."""
		self.screen = screen
		
		# Recalculate dialog position (centered)
		self.x = (screen.get_width() - self.width) // 2
		self.y = (screen.get_height() - self.height) // 2
		
		# Recalculate piece selection areas
		piece_size = 80
		spacing = 20
		start_x = self.x + (self.width - (piece_size * 4 + spacing * 3)) // 2
		start_y = self.y + 60
		
		self.piece_rects = []
		for i in range(4):
			rect = pygame.Rect(start_x + i * (piece_size + spacing), start_y, piece_size, piece_size)
			self.piece_rects.append(rect)


class VictoryScreen:
	"""Victory screen shown when the game ends in checkmate."""
	
	def __init__(self, screen: pygame.Surface, winner_color: Color, game_duration: str):
		self.screen = screen
		self.winner_color = winner_color
		self.game_duration = game_duration
		self.title_font = load_font(54)
		self.subtitle_font = load_font(30)
		self.button_font = load_font(22)
		self.info_font = load_font(18)
		
		# Dialog dimensions
		self.width = 600
		self.height = 400
		self.x = (screen.get_width() - self.width) // 2
		self.y = (screen.get_height() - self.height) // 2
		
		# Create buttons
		button_width = 200
		button_height = 50
		button_spacing = 20
		button_y = self.y + self.height - 100
		
		center_x = self.x + self.width // 2
		self.new_game_button = Button(
			center_x - button_width - button_spacing // 2,
			button_y,
			button_width,
			button_height,
			"New Game",
			self.button_font
		)
		self.menu_button = Button(
			center_x + button_spacing // 2,
			button_y,
			button_width,
			button_height,
			"Main Menu",
			self.button_font
		)
	
	def handle_event(self, event: pygame.event.Event) -> Optional[str]:
		"""Handle victory screen events, return action or None."""
		if event.type == pygame.MOUSEMOTION:
			mouse_pos = event.pos
			self.new_game_button.update(mouse_pos)
			self.menu_button.update(mouse_pos)
		elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
			if self.new_game_button.is_clicked(event):
				return 'new_game'
			elif self.menu_button.is_clicked(event):
				return 'menu'
		
		return None

	def draw(self) -> None:
		"""Draw the victory screen."""
		# Semi-transparent overlay
		overlay = pygame.Surface((self.screen.get_width(), self.screen.get_height()), pygame.SRCALPHA)
		overlay.fill((5, 8, 14, 205))
		self.screen.blit(overlay, (0, 0))
		
		# Dialog background with gradient effect
		dialog_rect = pygame.Rect(self.x, self.y, self.width, self.height)
		draw_panel(self.screen, dialog_rect, fill_color=(30, 38, 54), border_color=(118, 140, 171), radius=18)
		
		glow_surface = pygame.Surface((self.width, 130), pygame.SRCALPHA)
		pygame.draw.ellipse(glow_surface, (255, 205, 96, 36), (30, 6, self.width - 60, 118))
		self.screen.blit(glow_surface, (self.x, self.y + 14))
		
		# Victory title
		winner_name = self.winner_color.value.capitalize()
		title_text = "CHECKMATE!"
		title_surface = self.title_font.render(title_text, True, (255, 215, 0))
		title_rect = title_surface.get_rect(centerx=self.x + self.width // 2, top=self.y + 40)
		self.screen.blit(title_surface, title_rect)
		
		# Winner announcement
		winner_text = f"{winner_name} Wins!"
		winner_color = (255, 255, 255) if self.winner_color == Color.WHITE else (200, 200, 200)
		winner_surface = self.subtitle_font.render(winner_text, True, winner_color)
		winner_rect = winner_surface.get_rect(centerx=self.x + self.width // 2, top=self.y + 130)
		self.screen.blit(winner_surface, winner_rect)
		
		# Game duration
		duration_text = f"Game Duration: {self.game_duration}"
		duration_surface = self.info_font.render(duration_text, True, (189, 204, 226))
		duration_rect = duration_surface.get_rect(centerx=self.x + self.width // 2, top=self.y + 200)
		self.screen.blit(duration_surface, duration_rect)
		
		# Draw buttons
		self.new_game_button.draw(self.screen)
		self.menu_button.draw(self.screen)
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the victory screen when window dimensions change."""
		self.screen = screen
		
		# Recalculate dialog position (centered)
		self.x = (screen.get_width() - self.width) // 2
		self.y = (screen.get_height() - self.height) // 2
		
		# Recalculate button positions
		button_width = 200
		button_spacing = 20
		button_y = self.y + self.height - 100
		center_x = self.x + self.width // 2
		
		self.new_game_button.rect.x = center_x - button_width - button_spacing // 2
		self.new_game_button.rect.y = button_y
		self.menu_button.rect.x = center_x + button_spacing // 2
		self.menu_button.rect.y = button_y


class MainMenu:
	"""Main menu screen with navigation buttons."""
	
	def __init__(self, screen: pygame.Surface):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# Fonts
		self.title_font = load_font(58)
		self.button_font = load_font(30)
		self.subtitle_font = load_font(21)
		self.meta_font = load_font(15)
		
		# Colors
		self.bg_color = UI_BG_TOP
		self.title_color = UI_TEXT_PRIMARY
		self.subtitle_color = UI_TEXT_MUTED
		self.panel_fill = (42, 52, 66)
		self.panel_border = (106, 120, 140)
		
		self.menu_panel_rect = pygame.Rect(0, 0, 0, 0)
		self.title_y = 150
		
		self.buttons = {
			'new_game': Button(0, 0, 300, 58, "New Game", self.button_font),
			'past_records': Button(0, 0, 300, 58, "Past Records", self.button_font),
			'settings': Button(0, 0, 300, 58, "Settings", self.button_font),
			'quit': Button(0, 0, 300, 58, "Quit", self.button_font),
		}

		self._layout_ui()

	def _layout_ui(self) -> None:
		"""Position menu elements based on current window dimensions."""
		self.title_y = max(140, min(190, self.screen_height // 4))
		panel_width = min(540, self.screen_width - 120)
		panel_height = min(430, self.screen_height - self.title_y - 110)
		panel_height = max(320, panel_height)
		panel_x = (self.screen_width - panel_width) // 2
		panel_y = self.title_y + 80
		self.menu_panel_rect = pygame.Rect(panel_x, panel_y, panel_width, panel_height)

		button_width = self.menu_panel_rect.width - 80
		button_height = 58
		available_height = self.menu_panel_rect.height - 130
		total_button_height = button_height * len(self.buttons)
		num_gaps = max(1, len(self.buttons) - 1)
		gap = max(12, min(24, (available_height - total_button_height) // num_gaps))
		start_y = self.menu_panel_rect.y + 70 + max(0, (available_height - (total_button_height + gap * num_gaps)) // 2)
		button_x = self.menu_panel_rect.centerx - button_width // 2

		for idx, button_name in enumerate(self.buttons):
			button = self.buttons[button_name]
			button.rect.x = button_x
			button.rect.y = start_y + idx * (button_height + gap)
			button.rect.width = button_width
			button.rect.height = button_height
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle menu events and return action if button clicked."""
		mouse_pos = pygame.mouse.get_pos()
		
		for button in self.buttons.values():
			button.update(mouse_pos)
		
		for event in events:
			for button_name, button in self.buttons.items():
				if button.is_clicked(event):
					return button_name
		
		return None

	def draw(self) -> None:
		"""Draw the main menu."""
		draw_app_background(self.screen)
		
		# Draw title
		title_text = self.title_font.render("QUANTUM CHESS", True, self.title_color)
		title_rect = title_text.get_rect(center=(self.screen_width // 2, self.title_y))
		self.screen.blit(title_text, title_rect)
		
		# Draw subtitle
		subtitle_text = self.subtitle_font.render("A Stochastic Chess Simulation", True, self.subtitle_color)
		subtitle_rect = subtitle_text.get_rect(center=(self.screen_width // 2, self.title_y + 42))
		self.screen.blit(subtitle_text, subtitle_rect)

		draw_panel(self.screen, self.menu_panel_rect, fill_color=self.panel_fill, border_color=self.panel_border, radius=18)
		header_text = self.meta_font.render("Main Menu", True, UI_TEXT_PRIMARY)
		header_rect = header_text.get_rect(topleft=(self.menu_panel_rect.x + 22, self.menu_panel_rect.y + 16))
		self.screen.blit(header_text, header_rect)
		help_text = self.meta_font.render("Mouse: Select • F11: Toggle Fullscreen", True, UI_TEXT_MUTED)
		help_rect = help_text.get_rect(topright=(self.menu_panel_rect.right - 20, self.menu_panel_rect.y + 16))
		self.screen.blit(help_text, help_rect)
		pygame.draw.line(
			self.screen,
			(96, 134, 174),
			(self.menu_panel_rect.x + 18, self.menu_panel_rect.y + 42),
			(self.menu_panel_rect.right - 18, self.menu_panel_rect.y + 42),
			2,
		)
		
		# Draw buttons
		for button in self.buttons.values():
			button.draw(self.screen)
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the menu when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self._layout_ui()


class SettingsScreen:
	"""Settings screen for board/piece themes and sound preference."""

	def __init__(self, screen: pygame.Surface, settings: AppSettings):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.settings = settings

		self.title_font = load_font(44)
		self.label_font = load_font(24)
		self.value_font = load_font(20)
		self.button_font = load_font(18)
		self.meta_font = load_font(15)

		self.bg_color = (18, 24, 38)
		self.title_color = UI_TEXT_PRIMARY
		self.label_color = (177, 198, 224)
		self.value_color = UI_TEXT_PRIMARY
		self.content_rect = pygame.Rect(0, 0, 0, 0)
		self.board_y = 250
		self.piece_y = 380

		assets = get_asset_loader()
		self.available_boards = sorted(assets.list_available_boards())
		self.available_piece_sets = sorted(assets.list_available_piece_sets())

		if not self.available_boards:
			self.available_boards = [self.settings.board_name]
		if not self.available_piece_sets:
			self.available_piece_sets = [self.settings.piece_set]

		if self.settings.board_name not in self.available_boards:
			self.settings.board_name = self.available_boards[0]
		if self.settings.piece_set not in self.available_piece_sets:
			self.settings.piece_set = self.available_piece_sets[0]

		self.board_index = self.available_boards.index(self.settings.board_name)
		self.piece_index = self.available_piece_sets.index(self.settings.piece_set)

		self.back_button = Button(0, 0, 160, 50, "Back", self.button_font)
		self.sound_button = Button(0, 0, 280, 60, "", self.button_font)
		self.board_prev_button = Button(0, 0, 70, 60, "◀", self.button_font)
		self.board_next_button = Button(0, 0, 70, 60, "▶", self.button_font)
		self.piece_prev_button = Button(0, 0, 70, 60, "◀", self.button_font)
		self.piece_next_button = Button(0, 0, 70, 60, "▶", self.button_font)

		self._refresh_labels()
		self.resize(screen)

	def _refresh_labels(self) -> None:
		self.sound_button.text = f"Sound: {'On' if self.settings.sound_enabled else 'Off'}"
		self.settings.board_name = self.available_boards[self.board_index]
		self.settings.piece_set = self.available_piece_sets[self.piece_index]

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		mouse_pos = pygame.mouse.get_pos()

		for button in [
			self.back_button,
			self.sound_button,
			self.board_prev_button,
			self.board_next_button,
			self.piece_prev_button,
			self.piece_next_button,
		]:
			button.update(mouse_pos)

		for event in events:
			if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
				return "menu"

			if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				before = replace(self.settings)
				if self.back_button.is_clicked(event):
					return "menu"
				if self.sound_button.is_clicked(event):
					self.settings.sound_enabled = not self.settings.sound_enabled
					self._refresh_labels()
				elif self.board_prev_button.is_clicked(event):
					self.board_index = (self.board_index - 1) % len(self.available_boards)
					self._refresh_labels()
				elif self.board_next_button.is_clicked(event):
					self.board_index = (self.board_index + 1) % len(self.available_boards)
					self._refresh_labels()
				elif self.piece_prev_button.is_clicked(event):
					self.piece_index = (self.piece_index - 1) % len(self.available_piece_sets)
					self._refresh_labels()
				elif self.piece_next_button.is_clicked(event):
					self.piece_index = (self.piece_index + 1) % len(self.available_piece_sets)
					self._refresh_labels()
				if self.settings != before:
					self.settings.save()

		return None

	def draw(self) -> None:
		draw_app_background(self.screen)

		draw_panel(self.screen, self.content_rect, fill_color=(42, 53, 68), border_color=(106, 121, 141), radius=16)

		title = self.title_font.render("Settings", True, self.title_color)
		title_rect = title.get_rect(center=(self.screen_width // 2, self.content_rect.y - 34))
		self.screen.blit(title, title_rect)
		subtitle = self.meta_font.render("Board, pieces, and audio preferences", True, UI_TEXT_MUTED)
		subtitle_rect = subtitle.get_rect(center=(self.screen_width // 2, self.content_rect.y - 10))
		self.screen.blit(subtitle, subtitle_rect)

		header_text = self.meta_font.render("Appearance", True, UI_TEXT_PRIMARY)
		self.screen.blit(header_text, (self.content_rect.x + 24, self.content_rect.y + 16))
		pygame.draw.line(
			self.screen,
			(109, 124, 144),
			(self.content_rect.x + 20, self.content_rect.y + 38),
			(self.content_rect.right - 20, self.content_rect.y + 38),
			2,
		)

		board_label = self.label_font.render("Board Theme", True, self.label_color)
		piece_label = self.label_font.render("Piece Set", True, self.label_color)
		board_value = self.value_font.render(self.settings.board_name, True, self.value_color)
		piece_value = self.value_font.render(self.settings.piece_set, True, self.value_color)
		center_x = self.screen_width // 2

		self.screen.blit(board_label, board_label.get_rect(center=(center_x, self.board_y - 55)))
		self.screen.blit(piece_label, piece_label.get_rect(center=(center_x, self.piece_y - 55)))

		board_value_bg = board_value.get_rect(center=(center_x, self.board_y)).inflate(38, 18)
		piece_value_bg = piece_value.get_rect(center=(center_x, self.piece_y)).inflate(38, 18)
		draw_panel(self.screen, board_value_bg, fill_color=(50, 62, 79), border_color=(117, 132, 152), radius=10)
		draw_panel(self.screen, piece_value_bg, fill_color=(50, 62, 79), border_color=(117, 132, 152), radius=10)
		self.screen.blit(board_value, board_value.get_rect(center=board_value_bg.center))
		self.screen.blit(piece_value, piece_value.get_rect(center=piece_value_bg.center))

		for button in [
			self.back_button,
			self.sound_button,
			self.board_prev_button,
			self.board_next_button,
			self.piece_prev_button,
			self.piece_next_button,
		]:
			button.draw(self.screen)

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()

		center_x = self.screen_width // 2
		content_width = min(700, self.screen_width - 120)
		content_height = min(460, self.screen_height - 220)
		content_height = max(390, content_height)
		content_x = center_x - content_width // 2
		content_y = max(140, self.screen_height // 2 - content_height // 2 + 30)
		self.content_rect = pygame.Rect(content_x, content_y, content_width, content_height)
		self.board_y = self.content_rect.y + 150
		self.piece_y = self.content_rect.y + 280

		self.back_button.rect.x = 34
		self.back_button.rect.y = 26

		offset = max(190, self.content_rect.width // 2 - 90)
		self.board_prev_button.rect.x = center_x - offset
		self.board_prev_button.rect.y = self.board_y - 30
		self.board_next_button.rect.x = center_x + offset - self.board_next_button.rect.width
		self.board_next_button.rect.y = self.board_y - 30

		self.piece_prev_button.rect.x = center_x - offset
		self.piece_prev_button.rect.y = self.piece_y - 30
		self.piece_next_button.rect.x = center_x + offset - self.piece_next_button.rect.width
		self.piece_next_button.rect.y = self.piece_y - 30

		self.sound_button.rect.x = center_x - 140
		self.sound_button.rect.y = self.content_rect.bottom - 76


class GameSetupScreen:
	"""Pre-game configuration for human and bot quantum matches."""

	def __init__(self, screen: pygame.Surface, settings: AppSettings):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.settings = settings

		self.title_font = load_font(44)
		self.label_font = load_font(22)
		self.value_font = load_font(18)
		self.meta_font = load_font(15)

		self.controller_options = list(CONTROLLER_ORDER)
		self.delay_options = [0, 250, 800]
		self.move_time_limit_options: list[Optional[int]] = [None, 120, 250, 500, 900, 1500]
		self.white_index = 0
		self.black_index = 1 if len(self.controller_options) > 1 else 0
		self.delay_index = 0
		self.move_time_limit_index = 2
		self.seed_mode = "auto"
		self.seed_text = ""
		self.seed_input_active = False
		self.status_message = "Choose sides, seed mode, delay, and move think-time limit."
		self.status_color = UI_TEXT_MUTED
		self.content_rect = pygame.Rect(0, 0, 0, 0)
		self.seed_input_rect = pygame.Rect(0, 0, 0, 0)

		self.back_button = Button(0, 0, 160, 50, "Back", load_font(18))
		self.start_button = Button(0, 0, 180, 54, "Start Match", load_font(18))
		self.white_button = Button(0, 0, 320, 54, "", load_font(18))
		self.black_button = Button(0, 0, 320, 54, "", load_font(18))
		self.seed_mode_button = Button(0, 0, 320, 54, "", load_font(18))
		self.delay_button = Button(0, 0, 320, 54, "", load_font(18))
		self.move_time_limit_button = Button(0, 0, 320, 54, "", load_font(18))

		self._refresh_labels()
		self.resize(screen)

	def _refresh_labels(self) -> None:
		move_time_limit = self.move_time_limit_options[self.move_time_limit_index]
		move_time_label = "Off" if move_time_limit is None else f"{move_time_limit} ms"
		self.white_button.text = f"White: {controller_label(self.controller_options[self.white_index])}"
		self.black_button.text = f"Black: {controller_label(self.controller_options[self.black_index])}"
		self.seed_mode_button.text = f"Seed Mode: {self.seed_mode.capitalize()}"
		self.delay_button.text = f"Bot Delay: {self.delay_options[self.delay_index]} ms"
		self.move_time_limit_button.text = f"Move Limit: {move_time_label}"

	def _seed_value(self) -> Optional[int]:
		if self.seed_mode != "manual":
			return None
		if not self.seed_text:
			return None
		return int(self.seed_text)

	def _build_match_config(self) -> Optional[MatchConfig]:
		if self.seed_mode == "manual" and not self.seed_text:
			self.status_message = "Enter a numeric seed or switch seed mode back to Auto."
			self.status_color = (255, 150, 150)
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

	def handle_events(self, events: list[pygame.event.Event]):
		mouse_pos = pygame.mouse.get_pos()

		for button in [
			self.back_button,
			self.start_button,
			self.white_button,
			self.black_button,
			self.seed_mode_button,
			self.delay_button,
			self.move_time_limit_button,
		]:
			button.update(mouse_pos)

		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "menu"
				if self.seed_input_active and self.seed_mode == "manual":
					if event.key == pygame.K_RETURN:
						config = self._build_match_config()
						if config is not None:
							return config
					elif event.key == pygame.K_BACKSPACE:
						self.seed_text = self.seed_text[:-1]
					elif event.unicode.isascii() and event.unicode.isdecimal() and len(self.seed_text) < 18:
						self.seed_text += event.unicode

			elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				if self.back_button.is_clicked(event):
					return "menu"
				if self.start_button.is_clicked(event):
					config = self._build_match_config()
					if config is not None:
						return config
				elif self.white_button.is_clicked(event):
					self.white_index = (self.white_index + 1) % len(self.controller_options)
					self._refresh_labels()
				elif self.black_button.is_clicked(event):
					self.black_index = (self.black_index + 1) % len(self.controller_options)
					self._refresh_labels()
				elif self.seed_mode_button.is_clicked(event):
					self.seed_mode = "manual" if self.seed_mode == "auto" else "auto"
					self.seed_input_active = self.seed_mode == "manual"
					if self.seed_mode == "auto":
						self.seed_text = ""
					self._refresh_labels()
				elif self.delay_button.is_clicked(event):
					self.delay_index = (self.delay_index + 1) % len(self.delay_options)
					self._refresh_labels()
				elif self.move_time_limit_button.is_clicked(event):
					self.move_time_limit_index = (self.move_time_limit_index + 1) % len(self.move_time_limit_options)
					self._refresh_labels()
				else:
					self.seed_input_active = self.seed_mode == "manual" and self.seed_input_rect.collidepoint(event.pos)

		return None

	def draw(self) -> None:
		draw_app_background(self.screen)
		draw_panel(self.screen, self.content_rect, fill_color=(42, 53, 68), border_color=(106, 121, 141), radius=16)

		title = self.title_font.render("Match Setup", True, UI_TEXT_PRIMARY)
		self.screen.blit(title, title.get_rect(center=(self.screen_width // 2, self.content_rect.y - 34)))
		subtitle = self.meta_font.render("Configure human-vs-bot or bot-vs-bot quantum play", True, UI_TEXT_MUTED)
		self.screen.blit(subtitle, subtitle.get_rect(center=(self.screen_width // 2, self.content_rect.y - 10)))

		for index, (label, button) in enumerate([
			("White Side", self.white_button),
			("Black Side", self.black_button),
			("Seed Mode", self.seed_mode_button),
			("Bot Delay", self.delay_button),
			("Move Time", self.move_time_limit_button),
		]):
			label_surface = self.label_font.render(label, True, (177, 198, 224))
			label_rect = label_surface.get_rect(x=self.content_rect.x + 50, y=button.rect.y + 8)
			self.screen.blit(label_surface, label_rect)
			button.draw(self.screen)

		if self.seed_mode == "manual":
			label_surface = self.label_font.render("Manual Seed", True, (177, 198, 224))
			self.screen.blit(label_surface, (self.content_rect.x + 50, self.seed_input_rect.y + 6))
			draw_panel(
				self.screen,
				self.seed_input_rect,
				fill_color=(52, 63, 80),
				border_color=(146, 168, 196) if self.seed_input_active else (104, 121, 145),
				radius=10,
			)
			seed_display = self.seed_text if self.seed_text else "Type digits..."
			seed_color = UI_TEXT_PRIMARY if self.seed_text else UI_TEXT_MUTED
			seed_surface = self.value_font.render(seed_display, True, seed_color)
			self.screen.blit(seed_surface, seed_surface.get_rect(midleft=(self.seed_input_rect.x + 16, self.seed_input_rect.centery)))

		for button in [self.back_button, self.start_button]:
			button.draw(self.screen)

		status_lines = [self.status_message]
		line_y = self.start_button.rect.bottom + 4
		for line in status_lines:
			status_surface = self.meta_font.render(line, True, self.status_color)
			self.screen.blit(status_surface, status_surface.get_rect(centerx=self.content_rect.centerx, y=line_y))
			line_y += self.meta_font.get_linesize()

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()

		content_width = min(760, self.screen_width - 120)
		content_height = min(610, self.screen_height - 180)
		content_height = min(max(520, content_height), self.screen_height - 128)
		self.content_rect = pygame.Rect(
			(self.screen_width - content_width) // 2,
			max(120, self.screen_height // 2 - content_height // 2 + 30),
			content_width,
			content_height,
		)

		self.back_button.rect.x = 34
		self.back_button.rect.y = 26
		self.start_button.rect.centerx = self.content_rect.centerx
		self.start_button.rect.y = self.content_rect.bottom - 74
		# Rows close up when the window is too short for them, the seed box and Start.
		row_step = min(74, (content_height - 170) // 5)

		for index, button in enumerate([
			self.white_button,
			self.black_button,
			self.seed_mode_button,
			self.delay_button,
			self.move_time_limit_button,
		]):
			button.rect.x = self.content_rect.right - button.rect.width - 48
			button.rect.y = self.content_rect.y + 36 + index * row_step

		self.seed_input_rect = pygame.Rect(
			self.content_rect.right - 320 - 48,
			self.content_rect.y + 40 + 5 * row_step,
			320,
			50,
		)


class PastRecordsScreen:
	"""Screen to view list of past games from database."""
	
	def __init__(self, screen: pygame.Surface):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.font = load_font(18)
		self.title_font = load_font(30)
		self.small_font = load_font(15)
		
		# Colors
		self.bg_color = (18, 24, 38)
		self.panel_color = (41, 52, 67)
		self.hover_color = (57, 71, 91)
		self.selected_color = (74, 90, 113)
		
		# Load games from database
		self.db = get_database()
		self.games = self.db.get_recent_games(limit=50)
		
		# UI state
		self.scroll_offset = 0
		self.selected_game_index = None
		self.hovered_index = None
		
		# Game row height
		self.row_height = 78
		self.list_panel_width = 900
		self.list_panel_height = 700
		self.list_panel_x = 0
		self.list_panel_y = 140
		self.visible_rows = 1
		
		# Buttons
		self.back_button = Button(50, 50, 150, 50, "← Back", self.font)
		self.view_button = Button(self.screen_width - 200, 50, 150, 50, "View Replay", self.font)
		self.view_button.disabled = True
		self._layout_panels()

	def _layout_panels(self) -> None:
		"""Adapt panel dimensions to current window size."""
		self.list_panel_width = min(980, self.screen_width - 90)
		self.list_panel_width = max(660, self.list_panel_width)
		self.list_panel_height = min(700, self.screen_height - 210)
		self.list_panel_height = max(360, self.list_panel_height)
		self.list_panel_x = (self.screen_width - self.list_panel_width) // 2
		self.list_panel_y = 135
		self.visible_rows = max(1, (self.list_panel_height - 60) // self.row_height)
		if hasattr(self, "back_button"):
			self.back_button.rect.x = 36
			self.back_button.rect.y = 46
		if hasattr(self, "view_button"):
			self.view_button.rect.x = self.screen_width - self.view_button.rect.width - 36
			self.view_button.rect.y = 46
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle past records screen events."""
		mouse_pos = pygame.mouse.get_pos()
		
		# Update buttons
		self.back_button.update(mouse_pos)
		self.view_button.update(mouse_pos)
		
		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'menu'
				elif event.key == pygame.K_UP and self.selected_game_index is not None:
					self.selected_game_index = max(0, self.selected_game_index - 1)
					self._ensure_visible(self.selected_game_index)
				elif event.key == pygame.K_DOWN and self.selected_game_index is not None:
					self.selected_game_index = min(len(self.games) - 1, self.selected_game_index + 1)
					self._ensure_visible(self.selected_game_index)
				elif event.key == pygame.K_RETURN and self.selected_game_index is not None:
					return f'replay:{self.games[self.selected_game_index]["id"]}'
			
			elif event.type == pygame.MOUSEBUTTONDOWN:
				if event.button == 1:  # Left click
					if self.back_button.is_clicked(event):
						return 'menu'
					
					if self.view_button.is_clicked(event) and self.selected_game_index is not None:
						return f'replay:{self.games[self.selected_game_index]["id"]}'
					
					# Check if clicked on a game row
					clicked_index = self._get_clicked_game_index(event.pos)
					if clicked_index is not None:
						self.selected_game_index = clicked_index
						self.view_button.disabled = False
				
				elif event.button == 4:  # Scroll up
					self.scroll_offset = max(0, self.scroll_offset - 1)
				elif event.button == 5:  # Scroll down
					max_scroll = max(0, len(self.games) - self.visible_rows)
					self.scroll_offset = min(max_scroll, self.scroll_offset + 1)
			
			elif event.type == pygame.MOUSEMOTION:
				self.hovered_index = self._get_clicked_game_index(mouse_pos)
		
		return None
	
	def _get_clicked_game_index(self, mouse_pos: tuple[int, int]) -> Optional[int]:
		"""Get the index of the game clicked/hovered."""
		x, y = mouse_pos
		
		# Check if within list panel
		if not (self.list_panel_x <= x <= self.list_panel_x + self.list_panel_width):
			return None
		if not (self.list_panel_y + 60 <= y <= self.list_panel_y + self.list_panel_height):
			return None
		
		# Calculate row index
		relative_y = y - (self.list_panel_y + 60)
		row_index = relative_y // self.row_height + self.scroll_offset
		
		if 0 <= row_index < len(self.games):
			return row_index
		return None
	
	def _ensure_visible(self, index: int):
		"""Ensure the given index is visible in the scrollable list."""
		if index < self.scroll_offset:
			self.scroll_offset = index
		elif index >= self.scroll_offset + self.visible_rows:
			self.scroll_offset = index - self.visible_rows + 1
	
	def draw(self) -> None:
		"""Draw the past records screen."""
		draw_app_background(self.screen)

		# Draw title
		title = "Past Game Records"
		title_surface = self.title_font.render(title, True, UI_TEXT_PRIMARY)
		title_rect = title_surface.get_rect(center=(self.screen_width // 2, 84))
		self.screen.blit(title_surface, title_rect)
		subtitle = self.small_font.render("Scroll to browse • Enter to replay selected game", True, UI_TEXT_MUTED)
		subtitle_rect = subtitle.get_rect(center=(self.screen_width // 2, 112))
		self.screen.blit(subtitle, subtitle_rect)
		
		# Draw buttons
		self.back_button.draw(self.screen)
		self.view_button.draw(self.screen)
		
		# Draw list panel
		list_rect = pygame.Rect(self.list_panel_x, self.list_panel_y, self.list_panel_width, self.list_panel_height)
		draw_panel(self.screen, list_rect, fill_color=self.panel_color, border_color=(108, 122, 143), radius=14)
		
		# Draw column headers
		header_y = self.list_panel_y + 10
		header_font = load_font(18)
		col_game_x = 28
		col_players_x = int(self.list_panel_width * 0.18)
		col_winner_x = int(self.list_panel_width * 0.57)
		col_moves_x = int(self.list_panel_width * 0.76)
		col_duration_x = int(self.list_panel_width * 0.86)
		headers = [
			("Game #", col_game_x),
			("Players", col_players_x),
			("Winner", col_winner_x),
			("Moves", col_moves_x),
			("Duration", col_duration_x),
		]
		
		for header_text, x_offset in headers:
			header_surface = header_font.render(header_text, True, UI_TEXT_MUTED)
			self.screen.blit(header_surface, (self.list_panel_x + x_offset, header_y))
		
		# Draw separator line
		pygame.draw.line(self.screen, (116, 129, 148),
		                (self.list_panel_x + 10, self.list_panel_y + 50),
		                (self.list_panel_x + self.list_panel_width - 10, self.list_panel_y + 50), 2)
		
		# Draw games
		if not self.games:
			no_games_text = "No games found. Play some games to see them here!"
			text_surface = self.font.render(no_games_text, True, UI_TEXT_MUTED)
			text_rect = text_surface.get_rect(center=(self.screen_width // 2, self.screen_height // 2))
			self.screen.blit(text_surface, text_rect)
			return
		
		# Create clipping region for scrollable list
		clip_rect = pygame.Rect(self.list_panel_x, self.list_panel_y + 60,
		                        self.list_panel_width, self.list_panel_height - 60)
		self.screen.set_clip(clip_rect)
		
		# Draw visible games
		for i, game in enumerate(self.games[self.scroll_offset:self.scroll_offset + self.visible_rows + 1]):
			actual_index = i + self.scroll_offset
			y = self.list_panel_y + 60 + i * self.row_height
			
			# Draw row background
			row_rect = pygame.Rect(self.list_panel_x + 10, y, self.list_panel_width - 20, self.row_height - 5)
			
			if actual_index == self.selected_game_index:
				pygame.draw.rect(self.screen, self.selected_color, row_rect, border_radius=5)
			elif actual_index == self.hovered_index:
				pygame.draw.rect(self.screen, self.hover_color, row_rect, border_radius=5)
			
			# Format game data
			game_id = f"#{game['id']}"
			players = f"{game['white_player']} vs {game['black_player']}"
			winner = game['winner'].capitalize() if game['winner'] else 'Draw'
			moves = str(game['total_moves'])
			duration_sec = game['duration_seconds']
			duration = f"{duration_sec // 60}:{duration_sec % 60:02d}"
			
			# Truncate long player names
			player_char_limit = max(18, (self.list_panel_width - 360) // 7)
			if len(players) > player_char_limit:
				players = players[:player_char_limit - 3] + "..."
			
			# Draw game data
			data_y = y + 30
			data = [
				(game_id, col_game_x, (224, 228, 235)),
				(players, col_players_x, (206, 212, 223)),
				(winner, col_winner_x, (229, 205, 144) if game['result_type'] == 'checkmate' else (188, 195, 206)),
				(moves, col_moves_x, (188, 195, 206)),
				(duration, col_duration_x, (188, 195, 206)),
			]
			
			for text, x_offset, color in data:
				text_surface = self.small_font.render(text, True, color)
				self.screen.blit(text_surface, (self.list_panel_x + x_offset, data_y))
			
			# Draw result type (checkmate, stalemate, etc.)
			if game['result_type']:
				result_surface = load_font(12).render(game['result_type'], True, (150, 162, 179))
				self.screen.blit(result_surface, (self.list_panel_x + col_winner_x, data_y + 20))
		
		# Clear clipping
		self.screen.set_clip(None)
		
		# Draw scroll indicator if needed
		if len(self.games) > self.visible_rows:
			scroll_pct = self.scroll_offset / max(1, len(self.games) - self.visible_rows)
			indicator_height = max(30, (self.visible_rows / len(self.games)) * (self.list_panel_height - 60))
			indicator_y = self.list_panel_y + 60 + scroll_pct * (self.list_panel_height - 60 - indicator_height)
			
			scroll_rect = pygame.Rect(self.list_panel_x + self.list_panel_width - 15, indicator_y, 10, indicator_height)
			pygame.draw.rect(self.screen, (118, 132, 151), scroll_rect, border_radius=5)
		
		# Draw game count
		count_text = f"Showing {min(len(self.games), self.visible_rows)} of {len(self.games)} games"
		count_surface = self.small_font.render(count_text, True, UI_TEXT_MUTED)
		self.screen.blit(count_surface, (self.list_panel_x + 10, self.screen_height - 60))
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the past records screen when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self._layout_panels()


class GameReplayScreen:
	"""Screen to replay a past game move by move."""
	
	def __init__(self, screen: pygame.Surface, game_id: int, settings: Optional[AppSettings] = None):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.game_id = game_id
		self.settings = settings or AppSettings()
		
		# Fonts
		self.font = load_font(18)
		self.title_font = load_font(24)
		self.small_font = load_font(15)
		
		# Colors
		self.bg_color = (18, 24, 38)
		self.panel_color = (41, 52, 67)
		self.highlight_color = (70, 90, 124)
		
		# Load game data from database
		self.db = get_database()
		self.game_data = self.db.get_game_by_id(game_id)
		all_moves = self.db.get_game_moves(game_id)
		
		# Validate data
		if not self.game_data:
			raise ValueError(f"Game {game_id} not found in database")
		
		# Load assets
		self.assets = get_asset_loader()
		self.assets.load_board(self.settings.board_name)
		self.assets.load_pieces(self.settings.piece_set)
		if self.settings.sound_enabled:
			self.assets.load_sounds()
		else:
			self.assets.sounds = {}
		
		# Pre-validate moves and filter out invalid ones
		self.moves = self._validate_and_filter_moves(all_moves)
		
		# Initialize chess engine in replay mode
		self.engine = ChessEngine()
		
		# Replay state
		self.current_move_index = 0
		self.max_moves = len(self.moves)
		self.last_move_from = None
		self.last_move_to = None
		
		# Move list panel
		self.move_panel_width = 300
		
		# Control buttons (resize places them)
		self.back_button = Button(50, 50, 150, 50, "Back", self.font)
		self.first_button = Button(0, 0, 130, 50, "First", self.font)
		self.prev_button = Button(0, 0, 130, 50, "Previous", self.font)
		self.next_button = Button(0, 0, 130, 50, "Next", self.font)
		self.last_button = Button(0, 0, 130, 50, "Last", self.font)
		
		self.resize(screen)
		self._update_button_states()
	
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
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle replay screen events."""
		mouse_pos = pygame.mouse.get_pos()
		
		# Update buttons
		self.back_button.update(mouse_pos)
		self.first_button.update(mouse_pos)
		self.prev_button.update(mouse_pos)
		self.next_button.update(mouse_pos)
		self.last_button.update(mouse_pos)
		
		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'past_records'
				elif event.key == pygame.K_LEFT and not self.prev_button.disabled:
					self.current_move_index -= 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif event.key == pygame.K_RIGHT and not self.next_button.disabled:
					self.current_move_index += 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif event.key == pygame.K_HOME and not self.first_button.disabled:
					self.current_move_index = 0
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif event.key == pygame.K_END and not self.last_button.disabled:
					self.current_move_index = self.max_moves
					self._apply_moves_up_to_index()
					self._update_button_states()
			
			elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				if self.back_button.is_clicked(event):
					return 'past_records'
				elif self.first_button.is_clicked(event) and not self.first_button.disabled:
					self.current_move_index = 0
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.prev_button.is_clicked(event) and not self.prev_button.disabled:
					self.current_move_index -= 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.next_button.is_clicked(event) and not self.next_button.disabled:
					self.current_move_index += 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.last_button.is_clicked(event) and not self.last_button.disabled:
					self.current_move_index = self.max_moves
					self._apply_moves_up_to_index()
					self._update_button_states()
		
		return None
	
	def draw(self) -> None:
		"""Draw the replay screen."""
		draw_app_background(self.screen)
		
		# Draw title
		title = f"Game #{self.game_id} Replay"
		title_surface = self.title_font.render(title, True, UI_TEXT_PRIMARY)
		title_rect = title_surface.get_rect(center=(self.screen_width // 2, 44))
		self.screen.blit(title_surface, title_rect)
		
		# Draw game info
		info_y = 76
		white_player = self.game_data['white_player']
		black_player = self.game_data['black_player']
		winner = self.game_data['winner'].capitalize() if self.game_data['winner'] else 'Draw'
		
		info_text = f"{white_player} (White) vs {black_player} (Black) • Winner: {winner}"
		# Long names must stay clear of the Back button.
		info_text = QuantumGameScreen._clip_text_to_width(info_text, self.small_font, self.screen_width - 420)
		info_surface = self.small_font.render(info_text, True, UI_TEXT_MUTED)
		info_rect = info_surface.get_rect(center=(self.screen_width // 2, info_y))
		self.screen.blit(info_surface, info_rect)
		
		# Draw current position info
		position_y = 110
		current_turn = "White" if self.engine.board.turn == Color.WHITE else "Black"
		if self.replay_incomplete and self.current_move_index >= self.max_moves:
			position_text = "Replay incomplete: stored moves end here"
		elif self.current_move_index == 0:
			position_text = "Starting Position"
		elif self.current_move_index >= self.max_moves:
			position_text = "Final Position"
		else:
			last_move = self.moves[self.current_move_index - 1] if self.current_move_index > 0 else None
			if last_move:
				position_text = f"After Move {self.current_move_index}: {last_move['notation']} • Turn: {current_turn}"
			else:
				position_text = f"Position {self.current_move_index} • Turn: {current_turn}"
		
		position_surface = self.font.render(position_text, True, UI_TEXT_PRIMARY)
		position_rect = position_surface.get_rect(center=(self.screen_width // 2, position_y))
		self.screen.blit(position_surface, position_rect)
		
		# Draw buttons
		self.back_button.draw(self.screen)
		self.first_button.draw(self.screen)
		self.prev_button.draw(self.screen)
		self.next_button.draw(self.screen)
		self.last_button.draw(self.screen)
		
		# Draw board background
		board_frame = pygame.Rect(
			self.board_offset_x - 10,
			self.board_offset_y - 10,
			self.board_size + 20,
			self.board_size + 20,
		)
		draw_panel(self.screen, board_frame, fill_color=(38, 49, 63), border_color=(108, 122, 143), radius=16)
		
		board_surface = self.assets.get_board((self.board_size, self.board_size))
		if board_surface:
			self.screen.blit(board_surface, (self.board_offset_x, self.board_offset_y))
		else:
			self._draw_simple_board()
		
		# Highlight last move
		if self.last_move_from and self.last_move_to:
			self._highlight_square(self.last_move_from, (255, 255, 100, 100))
			self._highlight_square(self.last_move_to, (255, 255, 100, 120))
		
		# Highlight king if in check
		if self.engine.board.is_check:
			king_pos = self.engine._find_king(self.engine.board.turn)
			if king_pos:
				self._highlight_square(king_pos, (255, 80, 80, 150))
		
		# Draw pieces
		for piece in self.engine.board.pieces:
			pos = piece.primary_position
			if pos:
				sprite = self.assets.get_piece_sprite(
					piece.piece_type,
					piece.color,
					(self.square_size, self.square_size)
				)
				
				if sprite:
					x = self.board_offset_x + pos.col * self.square_size
					y = self.board_offset_y + pos.row * self.square_size
					self.screen.blit(sprite, (x, y))
		
		# Draw board coordinates
		self._draw_board_coordinates()
		
		# Draw move list panel
		self._draw_move_panel()
		
		# Draw move counter
		move_counter = f"Move {self.current_move_index} / {self.max_moves}"
		counter_surface = self.font.render(move_counter, True, UI_TEXT_PRIMARY)
		counter_rect = counter_surface.get_rect(center=(self.screen_width // 2, self.board_offset_y + self.board_size + 90))
		counter_bg = counter_rect.inflate(26, 14)
		draw_panel(self.screen, counter_bg, fill_color=(46, 58, 74), border_color=(112, 126, 147), radius=10)
		self.screen.blit(counter_surface, counter_rect)
	
	def _draw_move_panel(self):
		"""Draw the move list panel."""
		# Draw panel background
		panel_rect = pygame.Rect(self.move_panel_x, self.move_panel_y, self.move_panel_width, self.move_panel_height)
		draw_panel(self.screen, panel_rect, fill_color=self.panel_color, border_color=(108, 122, 143), radius=14)
		
		# Draw title
		title = "Move History"
		title_surface = load_font(26).render(title, True, UI_TEXT_PRIMARY)
		title_rect = title_surface.get_rect(centerx=self.move_panel_x + self.move_panel_width // 2, top=self.move_panel_y + 10)
		self.screen.blit(title_surface, title_rect)
		
		# Check if there are no valid moves
		if not self.moves:
			no_moves_text = "No valid moves to replay"
			no_moves_surface = self.small_font.render(no_moves_text, True, UI_TEXT_MUTED)
			no_moves_rect = no_moves_surface.get_rect(
				centerx=self.move_panel_x + self.move_panel_width // 2,
				centery=self.move_panel_y + self.move_panel_height // 2
			)
			self.screen.blit(no_moves_surface, no_moves_rect)
			return
		
		# Create clipping region
		clip_rect = pygame.Rect(self.move_panel_x + 10, self.move_panel_y + 50,
		                        self.move_panel_width - 20, self.move_panel_height - 60)
		self.screen.set_clip(clip_rect)
		
		# Draw moves
		y_offset = self.move_panel_y + 50
		line_height = 25
		move_font = load_font(18)
		
		# Calculate scroll position to keep current move visible
		visible_lines = (self.move_panel_height - 60) // line_height
		start_index = max(0, self.current_move_index - visible_lines + 3)
		
		for i, move in enumerate(self.moves[start_index:start_index + visible_lines], start=start_index):
			y = y_offset + (i - start_index) * line_height
			
			# Highlight current move
			if i == self.current_move_index - 1:
				highlight_rect = pygame.Rect(self.move_panel_x + 10, y - 2, self.move_panel_width - 20, line_height)
				pygame.draw.rect(self.screen, (78, 95, 120), highlight_rect, border_radius=4)
			
			# Format move number and notation
			move_num = i + 1
			color_text = "White" if move['color'] == 'white' else "Black"
			notation = move['notation']
			check_mark = " ✓" if move['is_checkmate'] else (" +" if move['is_check'] else "")
			
			# Draw move
			move_text = f"{move_num}. {color_text}: {notation}{check_mark}"
			text_color = UI_TEXT_PRIMARY if i < self.current_move_index else UI_TEXT_MUTED
			move_surface = move_font.render(move_text, True, text_color)
			self.screen.blit(move_surface, (self.move_panel_x + 20, y))
		
		# Clear clipping
		self.screen.set_clip(None)
	
	def _highlight_square(self, pos: Position, color: tuple) -> None:
		"""Highlight a square on the board."""
		x = self.board_offset_x + pos.col * self.square_size
		y = self.board_offset_y + pos.row * self.square_size
		
		highlight = pygame.Surface((self.square_size, self.square_size))
		highlight.set_alpha(color[3] if len(color) > 3 else 128)
		highlight.fill(color[:3])
		self.screen.blit(highlight, (x, y))
	
	def _draw_board_coordinates(self) -> None:
		"""Draw row and column labels around the board."""
		coord_font = load_font(16)
		files = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']
		ranks = ['8', '7', '6', '5', '4', '3', '2', '1']
		
		# Draw file labels (a-h) at bottom
		for col, file in enumerate(files):
			x = self.board_offset_x + col * self.square_size + self.square_size // 2
			y = self.board_offset_y + self.board_size + 11
			label = coord_font.render(file, True, (150, 150, 160))
			label_rect = label.get_rect(midtop=(x, y))
			self.screen.blit(label, label_rect)
		
		# Draw rank labels (1-8) on left
		for row, rank in enumerate(ranks):
			x = self.board_offset_x - 20
			y = self.board_offset_y + row * self.square_size + self.square_size // 2
			label = coord_font.render(rank, True, (150, 150, 160))
			label_rect = label.get_rect(center=(x, y))
			self.screen.blit(label, label_rect)
	
	def _draw_simple_board(self):
		"""Draw a simple fallback chess board."""
		light_color = (236, 226, 208)
		dark_color = (122, 152, 176)
		
		for row in range(8):
			for col in range(8):
				color = light_color if (row + col) % 2 == 0 else dark_color
				x = self.board_offset_x + col * self.square_size
				y = self.board_offset_y + row * self.square_size
				pygame.draw.rect(self.screen, color, (x, y, self.square_size, self.square_size))
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the replay screen when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# 112 px stay free below the board for the buttons and counter, 80 px beside it for ranks and margins.
		self.board_offset_y = max(140, min(180, self.screen_height - 640 - 112))
		board_size = min(640, self.screen_height - self.board_offset_y - 112, self.screen_width - self.move_panel_width - 80)
		self.board_size = board_size // 8 * 8
		self.square_size = self.board_size // 8
		self.move_panel_height = self.board_size
		
		# Recalculate board and panel positions (centered together)
		total_width = self.board_size + 20 + self.move_panel_width
		self.board_offset_x = (self.screen_width - total_width) // 2
		self.move_panel_x = self.board_offset_x + self.board_size + 20
		self.move_panel_y = self.board_offset_y
		
		# Recalculate button positions
		button_width = 130
		button_spacing = 10
		total_button_width = button_width * 4 + button_spacing * 3
		start_x = (self.screen_width - total_button_width) // 2
		button_y = self.board_offset_y + self.board_size + 24
		
		self.back_button.rect.x = 50
		self.back_button.rect.y = 50
		self.first_button.rect.x = start_x
		self.first_button.rect.y = button_y
		self.prev_button.rect.x = start_x + button_width + button_spacing
		self.prev_button.rect.y = button_y
		self.next_button.rect.x = start_x + (button_width + button_spacing) * 2
		self.next_button.rect.y = button_y
		self.last_button.rect.x = start_x + (button_width + button_spacing) * 3
		self.last_button.rect.y = button_y


class GameScreen:
	"""Chess game screen with board and pieces."""
	
	def __init__(self, screen: pygame.Surface, settings: Optional[AppSettings] = None):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.settings = settings or AppSettings()
		self.font = load_font(22)
		self.small_font = load_font(16)
		self.title_font = load_font(26)
		
		# Initialize chess engine and assets
		from backend.engine import ChessEngine
		from frontend.assets import get_asset_loader
		
		self.engine = ChessEngine(track_in_db=True)
		self.assets = get_asset_loader()
		
		# Start tracked game in database
		self.engine.start_tracked_game("Player 1", "Player 2")
		
		# Load Lichess assets
		self.assets.load_board(self.settings.board_name)
		self.assets.load_pieces(self.settings.piece_set)
		if self.settings.sound_enabled:
			self.assets.load_sounds()
		else:
			self.assets.sounds = {}
		
		# Board configuration - centered with room for side panels
		self.board_size = 560
		self.square_size = self.board_size // 8
		self.board_offset_x = (self.screen_width - self.board_size) // 2
		self.board_offset_y = (self.screen_height - self.board_size) // 2 - 10
		
		# Side panels for captured pieces
		self.panel_width = 200
		self.panel_height = self.board_size
		self.left_panel_x = self.board_offset_x - self.panel_width - 20
		self.right_panel_x = self.board_offset_x + self.board_size + 20
		self.panel_y = self.board_offset_y
		
		# Move history panel (below right panel)
		self.move_history_height = 150
		self.move_history_y = self.panel_y + self.panel_height + 20
		
		# Create undo button
		self.undo_button = Button(
			self.left_panel_x,
			self.panel_y + self.panel_height + 20,
			self.panel_width,
			50,
			"Undo Move",
			self.small_font
		)
		
		# Game state
		self.selected_piece = None
		self.selected_pos = None
		self.promotion_dialog = None
		self.victory_screen = None
		
		# Timer
		self.game_start_time = time.time()
		self.game_end_time = None
		self.tracked_game_completed = False
		
		# Colors
		self.bg_color = (18, 24, 38)
		self.panel_color = (31, 40, 57)
		self.panel_border_color = (101, 123, 152)
		
		# Animation state
		self.animating_piece = None
		self.animation_start = None
		self.animation_from = None
		self.animation_to = None
		self.animation_duration = 0.25  # 250ms
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle game events."""
		from backend.state import Position
		
		# Handle victory screen if active
		if self.victory_screen:
			for event in events:
				if event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN):
					action = self.victory_screen.handle_event(event)
					if action == 'new_game':
						return 'new_game'
					elif action == 'menu':
						return 'menu'
			return None
		
		# Handle promotion dialog if active
		if self.promotion_dialog:
			for event in events:
				if event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN):
					selected_piece = self.promotion_dialog.handle_event(event)
					if selected_piece:
						self.engine.promote_pawn(selected_piece)
						self.promotion_dialog = None
						
						# Now switch turn and update game state
						self.engine.board.turn = Color.BLACK if self.engine.board.turn == Color.WHITE else Color.WHITE
						self.engine.board.is_check = self.engine.is_in_check(self.engine.board.turn)
						self.engine.board.is_checkmate = self.engine.is_checkmate(self.engine.board.turn)
						self._handle_post_move_state(was_capture=False)
						
						return None
			return None
		
		# Normal game event handling
		mouse_pos = pygame.mouse.get_pos()
		
		# Update undo button
		self.undo_button.update(mouse_pos)
		
		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'menu'
				elif event.key == pygame.K_u or event.key == pygame.K_z:  # U or Z key for undo
					if self.engine.can_undo():
						self.engine.undo_move()
						self.selected_piece = None
						self.selected_pos = None
			
			elif event.type == pygame.MOUSEBUTTONDOWN:
				if event.button == 1:  # Left click
					# Check if undo button was clicked
					if self.undo_button.is_clicked(event):
						if self.engine.can_undo():
							self.engine.undo_move()
							self.selected_piece = None
							self.selected_pos = None
						continue
					
					mouse_x, mouse_y = event.pos
					
					# Convert screen coordinates to board position
					board_x = mouse_x - self.board_offset_x
					board_y = mouse_y - self.board_offset_y
					
					if 0 <= board_x < self.board_size and 0 <= board_y < self.board_size:
						col = board_x // self.square_size
						row = board_y // self.square_size
						clicked_pos = Position(row, col)
						
						if self.selected_piece and self.selected_pos:
							# Try to move
							target_piece = self.engine.board.get_piece_at(clicked_pos)
							
							# Start animation
							self.animating_piece = self.selected_piece
							self.animation_from = self.selected_pos
							self.animation_to = clicked_pos
							self.animation_start = time.time()
							
							success = self.engine.make_move(self.selected_pos, clicked_pos)
							
							if success:
								# Check if promotion is pending
								if self.engine.promotion_pending:
									piece, pos = self.engine.promotion_pending
									self.promotion_dialog = PromotionDialog(self.screen, piece.color, self.assets)
								else:
									self._handle_post_move_state(was_capture=target_piece is not None)
							
							self.selected_piece = None
							self.selected_pos = None
						else:
							# Select piece
							piece = self.engine.board.get_piece_at(clicked_pos)
							if piece and piece.color == self.engine.board.turn:
								self.selected_piece = piece
								self.selected_pos = clicked_pos
								self.assets.play_sound('select')
		
		return None

	def _complete_tracked_game_once(self) -> None:
		"""Persist the tracked game result one time only."""
		if self.tracked_game_completed:
			return

		if self.game_end_time is None:
			self.game_end_time = time.time()

		duration_seconds = int(self.game_end_time - self.game_start_time)
		self.engine.complete_tracked_game(duration_seconds)
		self.tracked_game_completed = True

	def _handle_post_move_state(self, was_capture: bool) -> None:
		"""Handle game-over checks and move feedback sounds."""
		if self.engine.board.is_checkmate:
			self.game_end_time = time.time()
			winner = Color.WHITE if self.engine.board.turn == Color.BLACK else Color.BLACK
			self.victory_screen = VictoryScreen(self.screen, winner, self._format_game_duration())
			self._complete_tracked_game_once()
			self.assets.play_sound('checkmate')
		elif self.engine.is_stalemate(self.engine.board.turn):
			self.game_end_time = time.time()
			self._complete_tracked_game_once()
		elif self.engine.board.is_check:
			self.assets.play_sound('check')
		elif was_capture:
			self.assets.play_sound('capture')
		else:
			self.assets.play_sound('move')
	
	def draw(self) -> None:
		"""Draw the chess board and pieces."""
		from backend.state import Position
		
		draw_app_background(self.screen)
		
		# Draw title and game info at top
		self._draw_header()
		
		# Draw side panels for captured pieces
		self._draw_captured_pieces_panel(Color.WHITE, self.left_panel_x, self.panel_y)
		self._draw_captured_pieces_panel(Color.BLACK, self.right_panel_x, self.panel_y)
		
		# Update and draw undo button
		self.undo_button.disabled = not self.engine.can_undo()
		self.undo_button.draw(self.screen)
		
		# Draw move history panel
		self._draw_move_history_panel()
		
		# Draw board background
		board_frame = pygame.Rect(
			self.board_offset_x - 10,
			self.board_offset_y - 10,
			self.board_size + 20,
			self.board_size + 20,
		)
		draw_panel(self.screen, board_frame, fill_color=(27, 35, 49), border_color=(98, 124, 162), radius=16)
		
		board_surface = self.assets.get_board((self.board_size, self.board_size))
		if board_surface:
			self.screen.blit(board_surface, (self.board_offset_x, self.board_offset_y))
		else:
			self._draw_simple_board()
		
		# Draw board coordinates
		self._draw_board_coordinates()
		
		# Highlight king if in check
		if self.engine.board.is_check:
			king_pos = self.engine._find_king(self.engine.board.turn)
			if king_pos:
				self._highlight_square(king_pos, (255, 80, 80, 150))
		
		# Highlight selected square
		if self.selected_pos:
			self._highlight_square(self.selected_pos, (255, 255, 100, 120))
			
			# Highlight legal moves
			legal_moves = self.engine.get_legal_moves(self.selected_piece)
			for move_pos in legal_moves:
				target_piece = self.engine.board.get_piece_at(move_pos)
				if target_piece:
					# Capture indicator
					self._highlight_square(move_pos, (255, 100, 100, 100))
				else:
					# Move indicator
					self._draw_move_indicator(move_pos)
		
		# Draw pieces
		for piece in self.engine.board.pieces:
			pos = piece.primary_position
			if pos:
				# Skip animating piece during animation
				if self.animating_piece and piece == self.animating_piece and self._is_animating():
					continue
				
				sprite = self.assets.get_piece_sprite(
					piece.piece_type,
					piece.color,
					(self.square_size, self.square_size)
				)
				
				if sprite:
					x = self.board_offset_x + pos.col * self.square_size
					y = self.board_offset_y + pos.row * self.square_size
					self.screen.blit(sprite, (x, y))
		
		# Draw animating piece on top
		self._draw_animated_piece()
		
		# Draw promotion dialog if active
		if self.promotion_dialog:
			self.promotion_dialog.draw()
		
		# Draw victory screen if active
		if self.victory_screen:
			self.victory_screen.draw()
		
		# Draw game status
		self._draw_status_bar()
		
		# Draw timer
		self._draw_timer()
	
	def _is_animating(self) -> bool:
		"""Check if a piece is currently animating."""
		if not self.animation_start or not self.animating_piece:
			return False
		
		elapsed = time.time() - self.animation_start
		return elapsed < self.animation_duration
	
	def _get_animation_progress(self) -> float:
		"""Get current animation progress (0.0 to 1.0) with easing."""
		if not self._is_animating():
			return 1.0
		
		elapsed = time.time() - self.animation_start
		progress = min(1.0, elapsed / self.animation_duration)
		
		# Ease-out quadratic for smooth deceleration
		progress = 1.0 - (1.0 - progress) ** 2
		
		return progress
	
	def _draw_animated_piece(self) -> None:
		"""Draw the currently animating piece at interpolated position."""
		if not self._is_animating() or not self.animating_piece:
			return
		
		# Get animation progress
		progress = self._get_animation_progress()
		
		# Calculate interpolated position
		start_x = self.board_offset_x + self.animation_from.col * self.square_size
		start_y = self.board_offset_y + self.animation_from.row * self.square_size
		end_x = self.board_offset_x + self.animation_to.col * self.square_size
		end_y = self.board_offset_y + self.animation_to.row * self.square_size
		
		current_x = start_x + (end_x - start_x) * progress
		current_y = start_y + (end_y - start_y) * progress
		
		# Get piece sprite
		sprite = self.assets.get_piece_sprite(
			self.animating_piece.piece_type,
			self.animating_piece.color,
			(self.square_size, self.square_size)
		)
		
		if sprite:
			# Draw with slight elevation effect (shadow)
			shadow_offset = 3
			shadow = pygame.Surface((self.square_size, self.square_size))
			shadow.set_alpha(60)
			shadow.fill((0, 0, 0))
			self.screen.blit(shadow, (current_x + shadow_offset, current_y + shadow_offset))
			
			# Draw the piece
			self.screen.blit(sprite, (current_x, current_y))
	
	def _draw_header(self) -> None:
		"""Draw the game header with title."""
		title = "QUANTUM CHESS"
		title_surface = self.title_font.render(title, True, UI_TEXT_PRIMARY)
		title_rect = title_surface.get_rect(centerx=self.screen_width // 2, top=20)
		self.screen.blit(title_surface, title_rect)
		
		subtitle_surface = self.small_font.render("Classical Rules", True, UI_TEXT_MUTED)
		subtitle_rect = subtitle_surface.get_rect(centerx=self.screen_width // 2, top=52)
		self.screen.blit(subtitle_surface, subtitle_rect)
	
	def _draw_captured_pieces_panel(self, color: Color, x: int, y: int) -> None:
		"""Draw panel showing captured pieces."""
		# Draw panel background
		panel_rect = pygame.Rect(x, y, self.panel_width, self.panel_height)
		draw_panel(self.screen, panel_rect, fill_color=self.panel_color, border_color=self.panel_border_color, radius=12)
		
		# Title
		title = f"{color.value.capitalize()} Captured"
		title_surface = self.small_font.render(title, True, UI_TEXT_MUTED)
		title_rect = title_surface.get_rect(centerx=x + self.panel_width // 2, top=y + 15)
		self.screen.blit(title_surface, title_rect)
		
		# Draw captured pieces
		captured = self.engine.board.captured_pieces[color]
		if not captured:
			empty_text = self.small_font.render("No captures", True, UI_TEXT_MUTED)
			empty_rect = empty_text.get_rect(center=(x + self.panel_width // 2, y + self.panel_height // 2))
			self.screen.blit(empty_text, empty_rect)
			return
		
		piece_size = 40
		pieces_per_row = 4
		padding = 10
		start_y = y + 50
		
		for i, piece in enumerate(captured):
			row = i // pieces_per_row
			col = i % pieces_per_row
			piece_x = x + padding + col * (piece_size + 5)
			piece_y = start_y + row * (piece_size + 5)
			
			sprite = self.assets.get_piece_sprite(piece.piece_type, piece.color, (piece_size, piece_size))
			if sprite:
				self.screen.blit(sprite, (piece_x, piece_y))
	
	def _draw_status_bar(self) -> None:
		"""Draw the status bar at the bottom."""
		status_y = self.screen_height - 34
		
		# Turn indicator
		turn_color = self.engine.board.turn.value.capitalize()
		turn_text = f"Turn: {turn_color}"
		
		# Add status
		if self.engine.board.is_checkmate:
			winner = "White" if self.engine.board.turn == Color.BLACK else "Black"
			status_text = f"CHECKMATE! {winner} Wins!"
			color = (255, 215, 0)
		elif self.engine.board.is_check:
			status_text = f"{turn_text} - CHECK!"
			color = (255, 100, 100)
		elif self.engine.is_stalemate(self.engine.board.turn):
			status_text = "STALEMATE - Draw!"
			color = (200, 200, 100)
		else:
			status_text = turn_text
			color = (200, 200, 200)
		
		status_surface = self.small_font.render(status_text, True, color)
		status_rect = status_surface.get_rect(center=(self.screen_width // 2, status_y))
		status_bg = status_rect.inflate(46, 16)
		draw_panel(self.screen, status_bg, fill_color=(31, 43, 61), border_color=(103, 132, 170), radius=10)
		self.screen.blit(status_surface, status_rect)
		
		# Hint
		hint = self.small_font.render("ESC: Menu • U/Z: Undo", True, UI_TEXT_MUTED)
		hint_rect = hint.get_rect(midbottom=(self.screen_width // 2, self.screen_height - 6))
		self.screen.blit(hint, hint_rect)
	
	def _draw_simple_board(self) -> None:
		"""Draw a simple fallback chess board."""
		light_color = (236, 226, 208)
		dark_color = (122, 152, 176)
		
		for row in range(8):
			for col in range(8):
				color = light_color if (row + col) % 2 == 0 else dark_color
				x = self.board_offset_x + col * self.square_size
				y = self.board_offset_y + row * self.square_size
				pygame.draw.rect(self.screen, color, (x, y, self.square_size, self.square_size))
	
	def _highlight_square(self, position, color) -> None:
		"""Highlight a square on the board."""
		x = self.board_offset_x + position.col * self.square_size
		y = self.board_offset_y + position.row * self.square_size
		
		highlight = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
		highlight.fill(color)
		self.screen.blit(highlight, (x, y))
	
	def _draw_move_indicator(self, position) -> None:
		"""Draw a circle indicator for possible moves."""
		x = self.board_offset_x + position.col * self.square_size + self.square_size // 2
		y = self.board_offset_y + position.row * self.square_size + self.square_size // 2
		
		# Draw concentric indicator for better visibility on any board theme.
		circle_surface = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
		center = (self.square_size // 2, self.square_size // 2)
		pygame.draw.circle(circle_surface, (95, 205, 168, 95), center, 16)
		pygame.draw.circle(circle_surface, (175, 242, 217, 180), center, 8)
		self.screen.blit(circle_surface, 
		                (self.board_offset_x + position.col * self.square_size,
		                 self.board_offset_y + position.row * self.square_size))
	
	def _format_game_duration(self) -> str:
		"""Format the game duration as MM:SS."""
		if self.game_end_time:
			elapsed = self.game_end_time - self.game_start_time
		else:
			elapsed = time.time() - self.game_start_time
		
		minutes = int(elapsed // 60)
		seconds = int(elapsed % 60)
		return f"{minutes:02d}:{seconds:02d}"
	
	def _draw_timer(self) -> None:
		"""Draw the game timer in the top right corner."""
		# Calculate position in top-right corner
		timer_text = f"Time: {self._format_game_duration()}"
		timer_surface = self.small_font.render(timer_text, True, (220, 231, 244))
		timer_rect = timer_surface.get_rect(topright=(self.screen_width - 30, 20))
		
		# Draw background panel
		padding = 10
		bg_rect = pygame.Rect(
			timer_rect.left - padding,
			timer_rect.top - padding,
			timer_rect.width + padding * 2,
			timer_rect.height + padding * 2
		)
		draw_panel(self.screen, bg_rect, fill_color=(33, 42, 59), border_color=(96, 122, 153), radius=10)
		
		# Draw timer text
		self.screen.blit(timer_surface, timer_rect)
	
	def _draw_board_coordinates(self) -> None:
		"""Draw A-H and 1-8 labels around the board."""
		coord_color = (180, 190, 200)
		
		# Column labels (a-h) at bottom
		for col in range(8):
			letter = chr(ord('a') + col)
			label_surface = self.small_font.render(letter.upper(), True, coord_color)
			label_rect = label_surface.get_rect(
				centerx=self.board_offset_x + col * self.square_size + self.square_size // 2,
				top=self.board_offset_y + self.board_size + 5
			)
			self.screen.blit(label_surface, label_rect)
			
			# Also at top
			label_rect_top = label_surface.get_rect(
				centerx=self.board_offset_x + col * self.square_size + self.square_size // 2,
				bottom=self.board_offset_y - 5
			)
			self.screen.blit(label_surface, label_rect_top)
		
		# Row labels (1-8) on sides
		for row in range(8):
			number = str(8 - row)
			label_surface = self.small_font.render(number, True, coord_color)
			
			# Left side
			label_rect_left = label_surface.get_rect(
				right=self.board_offset_x - 5,
				centery=self.board_offset_y + row * self.square_size + self.square_size // 2
			)
			self.screen.blit(label_surface, label_rect_left)
			
			# Right side
			label_rect_right = label_surface.get_rect(
				left=self.board_offset_x + self.board_size + 5,
				centery=self.board_offset_y + row * self.square_size + self.square_size // 2
			)
			self.screen.blit(label_surface, label_rect_right)
	
	def _draw_move_history_panel(self) -> None:
		"""Draw panel showing recent moves."""
		# Draw panel background
		panel_rect = pygame.Rect(
			self.right_panel_x,
			self.move_history_y,
			self.panel_width,
			self.move_history_height
		)
		draw_panel(self.screen, panel_rect, fill_color=self.panel_color, border_color=self.panel_border_color, radius=12)
		
		# Title
		title = "Move History"
		title_surface = self.small_font.render(title, True, UI_TEXT_MUTED)
		title_rect = title_surface.get_rect(
			centerx=self.right_panel_x + self.panel_width // 2,
			top=self.move_history_y + 10
		)
		self.screen.blit(title_surface, title_rect)
		
		pygame.draw.line(
			self.screen,
			(99, 122, 150),
			(self.right_panel_x + 12, self.move_history_y + 33),
			(self.right_panel_x + self.panel_width - 12, self.move_history_y + 33),
			1,
		)
		
		# Draw recent moves (last 6 moves)
		moves = self.engine.board.move_history_notation
		max_display = 6
		start_idx = max(0, len(moves) - max_display)
		display_moves = moves[start_idx:]
		
		move_font = load_font(15)
		y_offset = self.move_history_y + 40
		line_height = 18
		
		for i, move in enumerate(display_moves):
			move_num = start_idx + i + 1
			# Determine color (white or black move)
			color = (240, 240, 240) if move_num % 2 == 1 else (200, 200, 200)
			
			move_text = f"{move_num}. {move}"
			move_surface = move_font.render(move_text, True, color)
			move_rect = move_surface.get_rect(
				left=self.right_panel_x + 10,
				top=y_offset + i * line_height
			)
			self.screen.blit(move_surface, move_rect)
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the game screen when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# Recalculate board dimensions and position
		self.board_offset_x = (self.screen_width - self.board_size) // 2
		self.board_offset_y = (self.screen_height - self.board_size) // 2 - 10
		
		# Recalculate side panel positions
		self.left_panel_x = self.board_offset_x - self.panel_width - 20
		self.right_panel_x = self.board_offset_x + self.board_size + 20
		self.panel_y = self.board_offset_y
		
		# Recalculate move history position
		self.move_history_y = self.panel_y + self.panel_height + 20
		
		# Update undo button position
		self.undo_button.rect.x = self.left_panel_x
		self.undo_button.rect.y = self.panel_y + self.panel_height + 20
		
		# Update victory screen if it exists
		if self.victory_screen:
			self.victory_screen.resize(screen)
		
		# Update promotion dialog if it exists
		if self.promotion_dialog:
			self.promotion_dialog.resize(screen)


class QuantumGameScreen:
	"""Main gameplay screen driven by the quantum rules engine."""

	def __init__(
		self,
		screen: pygame.Surface,
		settings: Optional[AppSettings] = None,
		match_config: Optional[MatchConfig] = None,
	):
		from backend.quantum import QuantumChessEngine

		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.settings = settings or AppSettings()
		self.match_config = match_config or MatchConfig()
		self.runner: Optional[SimulationRunner] = None
		self.db = None

		if self.match_config.mode == "human_vs_human":
			self.engine = QuantumChessEngine()
		else:
			self.runner = SimulationRunner(self.match_config)
			self.engine = self.runner.engine
			self.db = get_database()
		self.initial_board_state = serialize_quantum_board(self.engine.board)

		self.assets = get_asset_loader()
		self.assets.load_board(self.settings.board_name)
		self.assets.load_pieces(self.settings.piece_set)
		if self.settings.sound_enabled:
			self.assets.load_sounds()
		else:
			self.assets.sounds = {}

		self.title_font = load_font(26)
		self.font = load_font(20)
		self.small_font = load_font(16)
		self.tiny_font = load_font(12)

		self.board_size = 560
		self.square_size = self.board_size // 8
		self.board_offset_x = 0
		self.board_offset_y = 0

		self.left_panel_width = 240
		self.right_panel_width = 290
		self.side_panel_gap = 28
		self.panel_y = 0

		self.mode = "regular"
		self.mode_buttons: dict[str, Button] = {
			"regular": Button(0, 0, 130, 44, "Regular", self.small_font),
			"split": Button(0, 0, 130, 44, "Split", self.small_font),
			"merge": Button(0, 0, 130, 44, "Merge", self.small_font),
		}
		self.undo_button = Button(0, 0, 170, 44, "Undo", self.small_font)
		self.end_match_button = Button(0, 0, 170, 44, "End Match (E)", self.small_font)

		self.selected_piece_id: Optional[str] = None
		self.selected_source: Optional[Position] = None
		self.split_first_target: Optional[Position] = None
		self.merge_second_source: Optional[Position] = None

		self.match_recorded = False
		self.match_id: Optional[int] = None
		self.next_bot_turn_at_ms = pygame.time.get_ticks() + self.match_config.bot_delay_ms
		self.pending_bot_decision = None
		self.analysis_paused = False
		self.analysis_cursor = 0
		self.analysis_snapshots: list[dict] = []
		self.analysis_live_snapshot: Optional[dict] = None

		self.status_message = "Choose a move mode, then select a piece branch."
		self.status_color = UI_TEXT_PRIMARY
		self.event_lines: list[str] = []
		if self._active_side_is_bot():
			self.status_message = f"{self._player_label(self.engine.board.turn)} is thinking..."
			self.status_color = (204, 220, 255)

		self.resize(screen)

	def _game_over(self) -> bool:
		return self.runner.match_finished if self.runner else self.engine.board.winner is not None

	def _active_side_is_bot(self) -> bool:
		return bool(
			self.runner
			and self.runner.current_controller.agent_identity.kind == "bot"
			and not self.runner.match_finished
		)

	def _allow_undo(self) -> bool:
		return self.runner is None and self.engine.can_undo()

	def _player_label(self, color: Color) -> str:
		if self.runner:
			summary = self.runner.summary_for(color)
			return f"{summary.agent.name} ({color.value.capitalize()})"
		if color == Color.WHITE:
			return "Player 1 (White)"
		return "Player 2 (Black)"

	def _match_result(self):
		return self.runner.result if self.runner else None

	def _schedule_next_bot_turn(self, *, immediate: bool = False) -> None:
		delay = 0 if immediate else self.match_config.bot_delay_ms
		self.next_bot_turn_at_ms = pygame.time.get_ticks() + delay
		self.pending_bot_decision = None

	def _set_board_from_snapshot(self, snapshot: dict) -> None:
		self.engine.board = deserialize_quantum_board(snapshot)
		self.engine.entanglement = EntanglementManager(self.engine.board)

	def _build_analysis_snapshots(self) -> list[dict]:
		if self.runner is not None:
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
			self.status_message = "Resumed live match view."
			self.status_color = UI_TEXT_PRIMARY
			if self._active_side_is_bot() and not self._game_over():
				self._schedule_next_bot_turn(immediate=True)
			return

		snapshots = self._build_analysis_snapshots()
		if len(snapshots) <= 1:
			self.status_message = "No previous moves available to review."
			self.status_color = UI_TEXT_MUTED
			return

		self.analysis_live_snapshot = serialize_quantum_board(self.engine.board)
		self.analysis_paused = True
		self.analysis_snapshots = snapshots
		self.analysis_cursor = len(snapshots) - 1
		self.pending_bot_decision = None
		self.status_message = "Replay paused. Use Left/Right to navigate, P to resume."
		self.status_color = (189, 212, 244)

	def _step_analysis_cursor(self, delta: int) -> None:
		if not self.analysis_paused or not self.analysis_snapshots:
			return
		new_cursor = max(0, min(len(self.analysis_snapshots) - 1, self.analysis_cursor + delta))
		if new_cursor == self.analysis_cursor:
			return
		self.analysis_cursor = new_cursor
		self._set_board_from_snapshot(self.analysis_snapshots[self.analysis_cursor])
		self._clear_selection()
		self.status_message = (
			f"Replay move {self.analysis_cursor}/{len(self.analysis_snapshots) - 1}. "
			"Press P to resume live play."
		)
		self.status_color = (189, 212, 244)

	def _end_current_match(self) -> None:
		if self.runner is None or self._game_over():
			return
		if self.analysis_paused:
			self._toggle_analysis_pause()
		if not self.engine.board.move_log:
			self.status_message = "Play at least one move before ending the match."
			self.status_color = UI_TEXT_MUTED
			return
		self.runner.finalize_aborted()
		self._persist_runner_result_if_needed()
		self.pending_bot_decision = None

	def _set_result_feedback(self) -> None:
		result = self._match_result()
		if result is None:
			return
		if result.winner is None:
			self.status_message = f"Draw: {result.result_type.replace('_', ' ')}."
			self.status_color = (214, 214, 180)
		else:
			self.status_message = (
				f"{self._player_label(result.winner)} won by "
				f"{result.result_type.replace('_', ' ')}."
			)
			self.status_color = (255, 215, 110)

	def _persist_runner_result_if_needed(self, *, aborted: bool = False) -> None:
		if self.runner is None or self.match_recorded:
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

	def _maybe_finalize_runner_state(self) -> None:
		if self.runner is None:
			return
		self.runner.refresh_state()
		if self.runner.match_finished:
			self._persist_runner_result_if_needed()

	def _commit_action(self, action: BotAction, *, decision=None):
		if _MOVE_DEBUG:
			_legal = is_legal_action(self.engine, action)
			print(f"[MOVE] {action.short_label()} | legal={_legal} | turn={self.engine.board.turn.value}")
		if self.runner:
			if decision is not None:
				outcome = self.runner.apply_chosen_decision(decision)
			else:
				outcome = self.runner.apply_action(action)
		else:
			outcome = apply_ai_action(self.engine, action)
		if hasattr(outcome, "success"):
			self._set_outcome_feedback(outcome)
			if outcome.success:
				self._clear_selection()
				self.assets.play_sound("capture" if outcome.capture_succeeded else "move")
				if self.runner:
					self._persist_runner_result_if_needed()
					if not self._game_over() and self._active_side_is_bot() and not self.analysis_paused:
						self._schedule_next_bot_turn()
			return outcome

		self._persist_runner_result_if_needed()
		return outcome

	def _perform_bot_turn(self) -> None:
		if (
			not self.runner
			or not self._active_side_is_bot()
			or self._game_over()
			or self.analysis_paused
		):
			return

		if self.pending_bot_decision is None:
			decision = self.runner.choose_action_for_current_turn()
			if decision is None:
				self._maybe_finalize_runner_state()
				return
			self.pending_bot_decision = decision

		if pygame.time.get_ticks() < self.next_bot_turn_at_ms:
			self.status_message = f"{self._player_label(self.engine.board.turn)} is thinking..."
			self.status_color = (204, 220, 255)
			return

		decision = self.pending_bot_decision
		self.pending_bot_decision = None
		self._commit_action(decision.action, decision=decision)
		if not self._game_over() and self._active_side_is_bot():
			self.status_message = f"{self._player_label(self.engine.board.turn)} is thinking..."
			self.status_color = (204, 220, 255)

	def _clear_selection(self) -> None:
		self.selected_piece_id = None
		self.selected_source = None
		self.split_first_target = None
		self.merge_second_source = None

	def _set_mode(self, mode: str) -> None:
		self.mode = mode
		self._clear_selection()
		self.status_message = f"Mode set to {mode.capitalize()}."
		self.status_color = UI_TEXT_PRIMARY

	def _set_outcome_feedback(self, outcome) -> None:
		self.event_lines = outcome.events[-5:] if outcome.events else []
		if not outcome.success:
			self.status_message = outcome.message
			self.status_color = (255, 135, 135)
			return
		if outcome.winner is not None:
			self.status_message = (
				f"{outcome.winner.value.capitalize()} wins: opponent king existence reached zero."
			)
			self.status_color = (255, 215, 110)
		elif outcome.capture_succeeded is True:
			self.status_message = "Capture succeeded."
			self.status_color = (255, 214, 140)
		elif outcome.capture_succeeded is False:
			self.status_message = "Capture attempt resolved."
			self.status_color = (204, 220, 255)
		else:
			self.status_message = outcome.message
			self.status_color = UI_TEXT_PRIMARY

	def _get_turn_piece_at(self, square: Position):
		return self.engine.preferred_piece_on_square(square, color=self.engine.board.turn)

	def _get_piece_at(self, square: Position):
		return self.engine.preferred_piece_on_square(square)

	def _handle_regular_click(self, square: Position) -> None:
		if self.selected_piece_id is None or self.selected_source is None:
			piece = self._get_turn_piece_at(square)
			if piece is None:
				self.status_message = "Select one of your piece branches first."
				self.status_color = UI_TEXT_MUTED
				return
			self.selected_piece_id = piece.piece_id
			self.selected_source = square
			self.status_message = f"Selected {piece.piece_type.value} at {square.to_algebraic()}."
			self.status_color = UI_TEXT_PRIMARY
			return

		reselect = self._get_turn_piece_at(square)
		if reselect is not None:
			self.selected_piece_id = reselect.piece_id
			self.selected_source = square
			self.status_message = f"Selected {reselect.piece_type.value} at {square.to_algebraic()}."
			self.status_color = UI_TEXT_PRIMARY
			return

		regular = self.engine.legal_regular_targets(self.selected_piece_id, self.selected_source)
		if square not in regular["moves"] and square not in regular["captures"]:
			self.status_message = "That square is not a legal destination."
			self.status_color = (255, 135, 135)
			return
		action = BotAction(
			action_kind=ActionKind.REGULAR,
			piece_id=self.selected_piece_id,
			source=self.selected_source,
			target=square,
			is_capture=square in regular["captures"],
		)
		self._commit_action(action)

	def _handle_split_click(self, square: Position) -> None:
		if self.selected_piece_id is None or self.selected_source is None:
			piece = self._get_turn_piece_at(square)
			if piece is None:
				self.status_message = "Select a source branch for split."
				self.status_color = UI_TEXT_MUTED
				return
			if not self._can_split_from_source(piece.piece_id, square):
				self.status_message = "This branch needs two legal split destinations."
				self.status_color = (255, 135, 135)
				return
			self.selected_piece_id = piece.piece_id
			self.selected_source = square
			self.status_message = "Select first split destination."
			self.status_color = UI_TEXT_PRIMARY
			return

		if self.split_first_target is None:
			# Check valid targets BEFORE checking for pieces.
			# A quantum piece can have branches on the intended target square;
			# the old order (piece-check first) would silently reselect that
			# piece instead of accepting the click as the first split target.
			first_targets = self._legal_split_first_targets(self.selected_piece_id, self.selected_source)
			if square in first_targets:
				self.split_first_target = square
				self.status_message = "Select second split destination."
				self.status_color = UI_TEXT_PRIMARY
				return

			# Square is not a valid first target — allow piece reselection.
			reselect = self._get_turn_piece_at(square)
			if reselect is not None:
				if self._can_split_from_source(reselect.piece_id, square):
					self.selected_piece_id = reselect.piece_id
					self.selected_source = square
					self.status_message = "Select first split destination."
					self.status_color = UI_TEXT_PRIMARY
				else:
					self.status_message = "This branch needs two legal split destinations."
					self.status_color = (255, 135, 135)
				return

			self.status_message = "Illegal first split destination."
			self.status_color = (255, 135, 135)
			return

		if square == self.split_first_target:
			self.split_first_target = None
			self.status_message = "First split destination cleared."
			self.status_color = UI_TEXT_MUTED
			return

		# Same fix for the second target: valid-target check before piece check.
		# The old code had no piece_id exclusion here either, so even clicking
		# the square occupied by the piece being split would trigger a reselect.
		second_targets = self.engine.legal_split_second_targets(
			self.selected_piece_id,
			self.selected_source,
			self.split_first_target,
		)
		if square in second_targets:
			# Use the same canonical (alphabetical) order that enumerate_legal_actions
			# stores in the legal-actions list.  Without this, the user clicking
			# the two targets in a different order from the engine's iteration order
			# produces a BotAction that doesn't compare equal to any legal action,
			# causing SimulationRunner to silently reject the move.
			_split_pair = sorted(
				[self.split_first_target, square],
				key=lambda p: p.to_algebraic(),
			)
			action = BotAction(
				action_kind=ActionKind.SPLIT,
				piece_id=self.selected_piece_id,
				source=self.selected_source,
				target=_split_pair[0],
				secondary=_split_pair[1],
			)
			self._commit_action(action)
			return

		# Square is not a valid second target — allow piece reselection only for
		# a different piece (not the one already being split).
		reselect = self._get_turn_piece_at(square)
		if reselect is not None and reselect.piece_id != self.selected_piece_id:
			if self._can_split_from_source(reselect.piece_id, square):
				self.selected_piece_id = reselect.piece_id
				self.selected_source = square
				self.split_first_target = None
				self.status_message = "Select first split destination."
				self.status_color = UI_TEXT_PRIMARY
			else:
				self.status_message = "This branch needs two legal split destinations."
				self.status_color = (255, 135, 135)
			return

		self.status_message = "Illegal second split destination."
		self.status_color = (255, 135, 135)

	def _handle_merge_click(self, square: Position) -> None:
		if self.selected_piece_id is None or self.selected_source is None:
			piece = self._get_turn_piece_at(square)
			if piece is None:
				self.status_message = "Select a source branch for merge."
				self.status_color = UI_TEXT_MUTED
				return
			second_sources = self.engine.legal_merge_second_sources(piece.piece_id, square)
			if not second_sources:
				self.status_message = "This branch cannot merge with another branch."
				self.status_color = (255, 135, 135)
				return
			self.selected_piece_id = piece.piece_id
			self.selected_source = square
			self.status_message = "Select second source branch."
			self.status_color = UI_TEXT_PRIMARY
			return

		if self.merge_second_source is None:
			reselect = self._get_turn_piece_at(square)
			if reselect is not None and reselect.piece_id != self.selected_piece_id:
				second_sources = self.engine.legal_merge_second_sources(reselect.piece_id, square)
				if second_sources:
					self.selected_piece_id = reselect.piece_id
					self.selected_source = square
					self.status_message = "Select second source branch."
					self.status_color = UI_TEXT_PRIMARY
				return

			legal_second = self.engine.legal_merge_second_sources(self.selected_piece_id, self.selected_source)
			if square not in legal_second:
				self.status_message = "Illegal second merge source."
				self.status_color = (255, 135, 135)
				return
			self.merge_second_source = square
			self.status_message = "Select merge destination."
			self.status_color = UI_TEXT_PRIMARY
			return

		legal_targets = self.engine.legal_merge_targets(
			self.selected_piece_id,
			self.selected_source,
			self.merge_second_source,
		)
		if square not in legal_targets:
			self.status_message = "Illegal merge destination."
			self.status_color = (255, 135, 135)
			return

		# Same canonical (alphabetical) source order as enumerate_legal_actions.
		first_source, second_source = sorted(
			[self.selected_source, self.merge_second_source],
			key=lambda p: p.to_algebraic(),
		)
		action = BotAction(
			action_kind=ActionKind.MERGE,
			piece_id=self.selected_piece_id,
			source=first_source,
			target=square,
			secondary=second_source,
		)
		self._commit_action(action)

	def _handle_board_click(self, square: Position) -> None:
		if self._game_over():
			return
		if self.analysis_paused:
			self.status_message = "Replay paused. Press P to resume live play."
			self.status_color = UI_TEXT_MUTED
			return
		if self._active_side_is_bot():
			self.status_message = f"{self._player_label(self.engine.board.turn)} is thinking..."
			self.status_color = (204, 220, 255)
			return
		if self.mode == "regular":
			self._handle_regular_click(square)
		elif self.mode == "split":
			self._handle_split_click(square)
		else:
			self._handle_merge_click(square)

	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		if not self.analysis_paused:
			self._maybe_finalize_runner_state()
		mouse_pos = pygame.mouse.get_pos()
		game_over = self._game_over()
		bot_turn = self._active_side_is_bot() and not self.analysis_paused

		for button in self.mode_buttons.values():
			button.disabled = game_over or bot_turn or self.analysis_paused
			button.update(mouse_pos)
		self.undo_button.update(mouse_pos)
		self.end_match_button.update(mouse_pos)
		self.undo_button.disabled = game_over or bot_turn or self.analysis_paused or not self._allow_undo()
		self.end_match_button.disabled = game_over or self.runner is None

		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return "menu"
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
					if event.key in (pygame.K_RETURN, pygame.K_n):
						return "new_game"
					continue
				if event.key in (pygame.K_u, pygame.K_z) and self._allow_undo():
					self.engine.undo_move()
					self._clear_selection()
					self.status_message = "Undid last move."
					self.status_color = UI_TEXT_PRIMARY
					self.event_lines = []
				elif event.key == pygame.K_1:
					self._set_mode("regular")
				elif event.key == pygame.K_2:
					self._set_mode("split")
				elif event.key == pygame.K_3:
					self._set_mode("merge")

			elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
				if game_over:
					continue
				if self.runner is not None and self.end_match_button.rect.collidepoint(event.pos):
					self._end_current_match()
					return None
				if self.analysis_paused:
					continue
				for mode_name, button in self.mode_buttons.items():
					if button.rect.collidepoint(event.pos):
						self._set_mode(mode_name)
						return None

				if self.undo_button.rect.collidepoint(event.pos) and self._allow_undo():
					self.engine.undo_move()
					self._clear_selection()
					self.status_message = "Undid last move."
					self.status_color = UI_TEXT_PRIMARY
					self.event_lines = []
					return None

				board_x = event.pos[0] - self.board_offset_x
				board_y = event.pos[1] - self.board_offset_y
				if 0 <= board_x < self.board_size and 0 <= board_y < self.board_size:
					col = board_x // self.square_size
					row = board_y // self.square_size
					self._handle_board_click(Position(row, col))

		if not game_over and bot_turn:
			self._perform_bot_turn()

		return None

	def _draw_header(self) -> None:
		title_surface = self.title_font.render("QUANTUM CHESS", True, UI_TEXT_PRIMARY)
		self.screen.blit(title_surface, title_surface.get_rect(centerx=self.screen_width // 2, top=self.title_y))

		if self.runner:
			subtitle = (
				f"{self._player_label(Color.WHITE)} vs {self._player_label(Color.BLACK)}"
				" • 1:Regular  2:Split  3:Merge"
			)
		else:
			subtitle = "Quantum Rules • 1:Regular  2:Split  3:Merge"
		subtitle = self._clip_text_to_width(subtitle, self.small_font, self.screen_width - 16)
		subtitle_surface = self.small_font.render(subtitle, True, UI_TEXT_MUTED)
		self.screen.blit(subtitle_surface, subtitle_surface.get_rect(centerx=self.screen_width // 2, top=self.subtitle_y))

	def _draw_mode_buttons(self) -> None:
		for mode_name, button in self.mode_buttons.items():
			if mode_name == self.mode:
				button.base_color = (53, 111, 96)
				button.hover_color = (67, 132, 115)
				button.base_border_color = (132, 196, 178)
				button.hover_border_color = (164, 224, 208)
			else:
				button.base_color = (60, 78, 100)
				button.hover_color = (72, 91, 115)
				button.base_border_color = (122, 138, 158)
				button.hover_border_color = (144, 162, 186)
			button.draw(self.screen)
		self.undo_button.draw(self.screen)
		if self.runner is not None:
			self.end_match_button.draw(self.screen)

	@staticmethod
	def _clip_text_to_width(text: str, font: pygame.font.Font, max_width: int) -> str:
		"""Clamp text to fit the given width, adding ellipsis when needed."""
		if font.size(text)[0] <= max_width:
			return text
		ellipsis = "..."
		if font.size(ellipsis)[0] >= max_width:
			return ""
		clipped = text
		while clipped and font.size(f"{clipped}{ellipsis}")[0] > max_width:
			clipped = clipped[:-1]
		return f"{clipped.rstrip()}{ellipsis}"

	def _wrap_text(
		self,
		text: str,
		font: pygame.font.Font,
		max_width: int,
		max_lines: Optional[int] = None,
	) -> list[str]:
		"""Word-wrap text to a target pixel width."""
		words = text.split()
		if not words:
			return [""]

		lines: list[str] = []
		current = ""
		index = 0

		while index < len(words):
			word = words[index]
			candidate = word if not current else f"{current} {word}"
			if font.size(candidate)[0] <= max_width:
				current = candidate
				index += 1
				continue

			if not current:
				current = self._clip_text_to_width(word, font, max_width)
				index += 1

			if max_lines is not None and len(lines) >= max_lines - 1:
				remainder = " ".join(words[index:])
				final_line = f"{current} {remainder}".strip()
				lines.append(self._clip_text_to_width(final_line, font, max_width))
				return lines

			lines.append(current)
			current = ""

		if current:
			lines.append(current)

		return lines[:max_lines] if max_lines else lines

	def _draw_probability_badge(self, x: int, y: int, probability: float) -> None:
		"""Render superposition probability with a low-opacity dark gradient badge."""
		percent = probability * 100.0
		label_value = f"{percent:.1f}".rstrip("0").rstrip(".")
		label = f"{label_value}%"
		label_surface = self.tiny_font.render(label, True, (248, 246, 224))
		padding_x = 5
		padding_y = 2
		badge_width = label_surface.get_width() + padding_x * 2
		badge_height = label_surface.get_height() + padding_y * 2
		badge_x = x + self.square_size - badge_width - 3
		badge_y = y + self.square_size - badge_height - 3

		badge_surface = pygame.Surface((badge_width, badge_height), pygame.SRCALPHA)
		height_denom = max(1, badge_height - 1)
		for row in range(badge_height):
			t = row / height_denom
			alpha = int(70 + 70 * t)
			pygame.draw.line(badge_surface, (8, 12, 20, alpha), (0, row), (badge_width, row))

		pygame.draw.rect(
			badge_surface,
			(255, 255, 255, 20),
			pygame.Rect(1, 1, badge_width - 2, max(2, badge_height // 3)),
			border_radius=4,
		)
		pygame.draw.rect(
			badge_surface,
			(220, 232, 246, 58),
			pygame.Rect(0, 0, badge_width, badge_height),
			width=1,
			border_radius=5,
		)
		self.screen.blit(badge_surface, (badge_x, badge_y))
		self.screen.blit(label_surface, (badge_x + padding_x, badge_y + padding_y))

	def _left_panel_rect(self) -> pygame.Rect:
		"""Compute the left side panel rectangle from current layout state."""
		return pygame.Rect(
			self.board_offset_x - self.left_panel_width - self.side_panel_gap,
			self.panel_y,
			self.left_panel_width,
			self.board_size,
		)

	def _right_panel_rect(self) -> pygame.Rect:
		"""Compute the right side panel rectangle from current layout state."""
		return pygame.Rect(
			self.board_offset_x + self.board_size + self.side_panel_gap,
			self.panel_y,
			self.right_panel_width,
			self.board_size,
		)

	def _last_observation_state(self) -> tuple[str, tuple[int, int, int]]:
		"""Return the latest observation state derived from event lines."""
		for line in reversed(self.event_lines):
			if "-> present." in line:
				return ("Positive", (156, 223, 186))
			if "-> absent." in line:
				return ("Negative", (255, 194, 149))
		return ("None", UI_TEXT_MUTED)

	def _captured_pieces(self, captor: Color) -> list:
		"""Return eliminated opponent pieces, interpreted as captured by `captor`."""
		opponent = Color.BLACK if captor == Color.WHITE else Color.WHITE
		return [
			piece
			for piece in self.engine.board.pieces.values()
			if piece.color == opponent and piece.is_eliminated()
		]

	def _draw_captured_row(self, panel_rect: pygame.Rect, y: int, label: str, pieces: list) -> int:
		"""Draw one compact captured-pieces row with icons and overflow count."""
		label_surface = self.tiny_font.render(label, True, (168, 189, 214))
		self.screen.blit(label_surface, (panel_rect.x + 14, y))

		icon_size = 20
		icon_spacing = 4
		start_x = panel_rect.x + 82
		max_icons = max(1, (panel_rect.right - start_x - 10) // (icon_size + icon_spacing))
		for index, piece in enumerate(pieces[:max_icons]):
			sprite = self.assets.get_piece_sprite(piece.piece_type, piece.color, (icon_size, icon_size))
			if sprite:
				self.screen.blit(sprite, (start_x + index * (icon_size + icon_spacing), y - 1))
		remaining = len(pieces) - max_icons
		if remaining > 0:
			more = self.tiny_font.render(f"+{remaining}", True, UI_TEXT_MUTED)
			self.screen.blit(more, (panel_rect.right - more.get_width() - 10, y + 2))
		return y + icon_size + 6

	def _draw_simple_board(self) -> None:
		light_color = (236, 226, 208)
		dark_color = (122, 152, 176)
		for row in range(8):
			for col in range(8):
				color = light_color if (row + col) % 2 == 0 else dark_color
				x = self.board_offset_x + col * self.square_size
				y = self.board_offset_y + row * self.square_size
				pygame.draw.rect(self.screen, color, (x, y, self.square_size, self.square_size))

	def _highlight_square(self, position: Position, color: tuple[int, int, int, int]) -> None:
		x = self.board_offset_x + position.col * self.square_size
		y = self.board_offset_y + position.row * self.square_size
		surface = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
		surface.fill(color)
		self.screen.blit(surface, (x, y))

	def _draw_move_indicator(self, position: Position, color: tuple[int, int, int, int]) -> None:
		x = self.board_offset_x + position.col * self.square_size + self.square_size // 2
		y = self.board_offset_y + position.row * self.square_size + self.square_size // 2
		circle_surface = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
		center = (self.square_size // 2, self.square_size // 2)
		pygame.draw.circle(circle_surface, color, center, 13)
		self.screen.blit(
			circle_surface,
			(
				self.board_offset_x + position.col * self.square_size,
				self.board_offset_y + position.row * self.square_size,
			),
		)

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

	def _draw_legal_source_hints(self) -> None:
		"""Draw subtle rounded-square hints for legal source branches only."""
		mode_colors: dict[str, tuple[tuple[int, int, int, int], tuple[int, int, int, int]]] = {
			"regular": ((118, 208, 171, 38), (174, 238, 214, 128)),
			"split": ((124, 184, 255, 36), (186, 220, 255, 124)),
			"merge": ((255, 188, 122, 36), (255, 220, 173, 128)),
		}
		fill_color, border_color = mode_colors.get(self.mode, ((138, 163, 194, 34), (194, 211, 230, 118)))
		padding = max(3, self.square_size // 12)
		radius = max(8, self.square_size // 6)

		for source in self._hint_source_squares():
			x = self.board_offset_x + source.col * self.square_size
			y = self.board_offset_y + source.row * self.square_size
			hint_surface = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
			hint_rect = pygame.Rect(
				padding,
				padding,
				self.square_size - padding * 2,
				self.square_size - padding * 2,
			)
			if hint_rect.width <= 0 or hint_rect.height <= 0:
				continue
			pygame.draw.rect(hint_surface, fill_color, hint_rect, border_radius=radius)
			pygame.draw.rect(hint_surface, border_color, hint_rect, width=2, border_radius=radius)
			self.screen.blit(hint_surface, (x, y))

	def _draw_branches(self) -> None:
		for piece in self.engine.board.pieces.values():
			for square, probability in piece.branches.items():
				sprite = self.assets.get_piece_sprite(
					piece.piece_type,
					piece.color,
					(self.square_size, self.square_size),
				)
				if not sprite:
					continue
				alpha = int(90 + probability * 165)
				alpha = max(50, min(255, alpha))
				sprite_draw = sprite.copy()
				sprite_draw.set_alpha(alpha)
				x = self.board_offset_x + square.col * self.square_size
				y = self.board_offset_y + square.row * self.square_size
				self.screen.blit(sprite_draw, (x, y))
				if probability < 0.999:
					self._draw_probability_badge(x, y, probability)

	def _draw_mode_highlights(self) -> None:
		if self.analysis_paused or self._active_side_is_bot() or self._game_over():
			return
		if self.selected_source:
			self._highlight_square(self.selected_source, (255, 233, 121, 110))

		if self.selected_piece_id is None or self.selected_source is None:
			return

		if self.mode == "regular":
			legal = self.engine.legal_regular_targets(self.selected_piece_id, self.selected_source)
			for square in legal["moves"]:
				self._draw_move_indicator(square, (120, 214, 174, 170))
			for square in legal["captures"]:
				self._highlight_square(square, (236, 121, 121, 100))
		elif self.mode == "split":
			if self.split_first_target is not None:
				self._highlight_square(self.split_first_target, (124, 184, 255, 130))
				candidates = self.engine.legal_split_second_targets(
					self.selected_piece_id,
					self.selected_source,
					self.split_first_target,
				)
			else:
				candidates = self._legal_split_first_targets(
					self.selected_piece_id,
					self.selected_source,
				)
			for square in candidates:
				self._draw_move_indicator(square, (119, 176, 255, 165))
		else:
			if self.merge_second_source is None:
				second_sources = self.engine.legal_merge_second_sources(self.selected_piece_id, self.selected_source)
				for square in second_sources:
					self._highlight_square(square, (255, 176, 96, 95))
			else:
				self._highlight_square(self.merge_second_source, (255, 176, 96, 130))
				targets = self.engine.legal_merge_targets(
					self.selected_piece_id,
					self.selected_source,
					self.merge_second_source,
				)
				for square in targets:
					self._draw_move_indicator(square, (255, 206, 120, 180))

	def _draw_board_coordinates(self) -> None:
		coord_color = (180, 190, 200)
		coord_gap = max(11, self.square_size // 6)
		for col in range(8):
			letter = chr(ord("a") + col).upper()
			label = self.small_font.render(letter, True, coord_color)
			rect = label.get_rect(
				centerx=self.board_offset_x + col * self.square_size + self.square_size // 2,
				top=self.board_offset_y + self.board_size + coord_gap,
			)
			self.screen.blit(label, rect)
		for row in range(8):
			number = str(8 - row)
			label = self.small_font.render(number, True, coord_color)
			rect = label.get_rect(
				right=self.board_offset_x - coord_gap,
				centery=self.board_offset_y + row * self.square_size + self.square_size // 2,
			)
			self.screen.blit(label, rect)

	def _draw_left_panel(self) -> None:
		panel_rect = self._left_panel_rect()
		draw_panel(self.screen, panel_rect, fill_color=(31, 40, 57), border_color=(101, 123, 152), radius=12)
		title = self.small_font.render("Turn Info", True, UI_TEXT_PRIMARY)
		self.screen.blit(title, (panel_rect.x + 14, panel_rect.y + 12))
		white_king_probability = self.engine.king_existence_probability(Color.WHITE)
		black_king_probability = self.engine.king_existence_probability(Color.BLACK)
		obs_state, obs_color = self._last_observation_state()
		entanglement_links = len(self.engine.board.entanglement_rules)
		entangled_value = f"Yes ({entanglement_links})" if entanglement_links else "No"
		selected_value = "-"
		if self.selected_piece_id and self.selected_source:
			selected_value = f"{self.selected_piece_id}@{self.selected_source.to_algebraic()}"

		rows: list[tuple[str, str, tuple[int, int, int]]] = [
			("Turn", self._player_label(self.engine.board.turn), UI_TEXT_PRIMARY),
			("Mode", self.mode.capitalize(), UI_TEXT_MUTED),
			("Move", str(self.engine.board.move_number), UI_TEXT_MUTED),
			("Kings", f"W {white_king_probability:.3f} | B {black_king_probability:.3f}", (194, 208, 229)),
			("Obs", obs_state, obs_color),
			("Entangled", entangled_value, (190, 208, 234)),
			("Selected", selected_value, UI_TEXT_MUTED),
		]
		if self.analysis_paused and self.analysis_snapshots:
			rows.append(
				(
					"Replay",
					f"{self.analysis_cursor}/{len(self.analysis_snapshots) - 1}",
					(189, 212, 244),
				)
			)

		row_y = panel_rect.y + 44
		label_x = panel_rect.x + 14
		value_x = label_x + 84
		value_width = panel_rect.width - (value_x - panel_rect.x) - 14
		line_height = self.tiny_font.get_linesize() + 4

		for label, value, value_color in rows:
			label_surface = self.tiny_font.render(f"{label}:", True, (164, 183, 209))
			value_surface = self.tiny_font.render(
				self._clip_text_to_width(value, self.tiny_font, value_width),
				True,
				value_color,
			)
			self.screen.blit(label_surface, (label_x, row_y))
			self.screen.blit(value_surface, (value_x, row_y))
			row_y += line_height

		separator_y = row_y + 5
		pygame.draw.line(
			self.screen,
			(91, 114, 142),
			(panel_rect.x + 12, separator_y),
			(panel_rect.right - 12, separator_y),
			1,
		)
		if self.analysis_paused:
			hint_message = self._clip_text_to_width(
				"Replay paused  •  Left/Right Step  •  P Resume",
				self.tiny_font,
				panel_rect.width - 28,
			)
		elif self._active_side_is_bot():
			hint_message = self._clip_text_to_width(
				"Bot turn in progress  •  E End  •  P Pause  •  Esc",
				self.tiny_font,
				panel_rect.width - 28,
			)
		else:
			hint_message = self._clip_text_to_width(
				"1/2/3 Mode  •  U/Z Undo  •  E End  •  P Pause",
				self.tiny_font,
				panel_rect.width - 28,
			)
		hint_text = self.tiny_font.render(hint_message, True, (168, 189, 214))
		self.screen.blit(hint_text, (panel_rect.x + 14, separator_y + 10))

		captured_title_y = max(separator_y + 34, panel_rect.bottom - 94)
		pygame.draw.line(
			self.screen,
			(91, 114, 142),
			(panel_rect.x + 12, captured_title_y - 6),
			(panel_rect.right - 12, captured_title_y - 6),
			1,
		)
		captured_title = self.small_font.render("Captured", True, UI_TEXT_PRIMARY)
		self.screen.blit(captured_title, (panel_rect.x + 14, captured_title_y))

		row_y = captured_title_y + 24
		row_y = self._draw_captured_row(panel_rect, row_y, "By White", self._captured_pieces(Color.WHITE))
		self._draw_captured_row(panel_rect, row_y, "By Black", self._captured_pieces(Color.BLACK))

	def _draw_right_panel(self) -> None:
		panel_rect = self._right_panel_rect()
		draw_panel(self.screen, panel_rect, fill_color=(31, 40, 57), border_color=(101, 123, 152), radius=12)
		text_x = panel_rect.x + 14
		max_text_width = panel_rect.width - 28

		title = self.small_font.render("Move Log", True, UI_TEXT_PRIMARY)
		self.screen.blit(title, (text_x, panel_rect.y + 12))
		pygame.draw.line(
			self.screen,
			(93, 118, 149),
			(panel_rect.x + 12, panel_rect.y + 34),
			(panel_rect.right - 12, panel_rect.y + 34),
			1,
		)

		move_lines = self.engine.board.move_log[-20:]
		y = panel_rect.y + 42
		for idx, move in enumerate(move_lines, start=max(1, len(self.engine.board.move_log) - len(move_lines) + 1)):
			move_text = self._clip_text_to_width(f"{idx}. {move}", self.tiny_font, max_text_width)
			text = self.tiny_font.render(move_text, True, UI_TEXT_MUTED)
			self.screen.blit(text, (text_x, y))
			y += 18
			if y > panel_rect.bottom - 140:
				break

		events_title = self.small_font.render("Last Events", True, UI_TEXT_PRIMARY)
		events_y = panel_rect.bottom - 120
		self.screen.blit(events_title, (text_x, events_y))

		event_lines_to_draw: list[str] = []
		for event in self.event_lines[-4:]:
			event_lines_to_draw.extend(self._wrap_text(event, self.tiny_font, max_text_width, max_lines=2))

		if not event_lines_to_draw:
			event_lines_to_draw = ["No events yet."]

		line_height = self.tiny_font.get_linesize() + 1
		max_event_lines = max(2, (panel_rect.bottom - (events_y + 24) - 12) // line_height)
		event_lines_to_draw = event_lines_to_draw[-max_event_lines:]

		y = events_y + 24
		for line in event_lines_to_draw:
			text = self.tiny_font.render(line, True, (192, 207, 228))
			self.screen.blit(text, (text_x, y))
			y += line_height

	def _draw_status_bar(self) -> None:
		status_width = min(self.board_size + 220, self.screen_width - 72)
		# Start below the file letters.
		letters_bottom = (
			self.board_offset_y + self.board_size
			+ max(11, self.square_size // 6) + self.small_font.get_linesize()
		)
		status_top = max(self.screen_height - 80, letters_bottom + 2)
		status_height = self.screen_height - 14 - status_top
		status_rect = pygame.Rect(
			(self.screen_width - status_width) // 2,
			status_top,
			status_width,
			status_height,
		)
		draw_panel(self.screen, status_rect, fill_color=(31, 43, 61), border_color=(103, 132, 170), radius=10)

		text_lines = self._wrap_text(
			self.status_message,
			self.small_font,
			status_rect.width - 30,
			max_lines=2,
		)
		line_height = self.small_font.get_linesize()
		text_block_height = len(text_lines) * line_height
		text_y = status_rect.y + (status_rect.height - text_block_height) // 2

		for line in text_lines:
			surface = self.small_font.render(line, True, self.status_color)
			rect = surface.get_rect(centerx=status_rect.centerx, y=text_y)
			self.screen.blit(surface, rect)
			text_y += line_height

	def _winner_popup_message(self) -> Optional[str]:
		"""Return centered winner text once the game has ended."""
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
		"""Draw modal winner dialog in the center of the screen."""
		message = self._winner_popup_message()
		if message is None:
			return

		overlay = pygame.Surface((self.screen_width, self.screen_height), pygame.SRCALPHA)
		overlay.fill((8, 12, 20, 170))
		self.screen.blit(overlay, (0, 0))

		dialog_width = min(620, self.screen_width - 56)
		dialog_height = 320 if self._match_result() is not None else 190
		dialog_rect = pygame.Rect(
			(self.screen_width - dialog_width) // 2,
			(self.screen_height - dialog_height) // 2,
			dialog_width,
			dialog_height,
		)
		draw_panel(
			self.screen,
			dialog_rect,
			fill_color=(30, 39, 56),
			border_color=(116, 139, 170),
			radius=16,
		)

		title_surface = self.small_font.render("Game Over", True, UI_TEXT_PRIMARY)
		self.screen.blit(
			title_surface,
			title_surface.get_rect(centerx=dialog_rect.centerx, top=dialog_rect.y + 22),
		)

		result = self._match_result()
		if result is not None and result.winner is None:
			winner_color = (224, 216, 176)
		elif result is not None and result.winner == Color.WHITE:
			winner_color = (244, 221, 164)
		elif result is not None and result.winner == Color.BLACK:
			winner_color = (198, 208, 224)
		else:
			winner_color = (244, 221, 164) if self.engine.board.winner == Color.WHITE else (198, 208, 224)
		message_y = dialog_rect.y + 78
		for message_line in self._wrap_text(message, self.font, dialog_width - 40, max_lines=2):
			message_surface = self.font.render(message_line, True, winner_color)
			self.screen.blit(message_surface, message_surface.get_rect(centerx=dialog_rect.centerx, top=message_y))
			message_y += self.font.get_linesize()

		if result is not None:
			lines = [
				f"Seed {result.seed} • {result.mode} • {result.full_moves} full moves",
				(
					f"White {result.white_summary.agent.name}: "
					f"{result.white_summary.actions_total} actions, "
					f"{result.white_summary.capture_successes}/{result.white_summary.capture_attempts} captures, "
					f"{result.white_summary.average_decision_time_ms:.2f} ms avg"
				),
				(
					f"Black {result.black_summary.agent.name}: "
					f"{result.black_summary.actions_total} actions, "
					f"{result.black_summary.capture_successes}/{result.black_summary.capture_attempts} captures, "
					f"{result.black_summary.average_decision_time_ms:.2f} ms avg"
				),
				(
					f"Avg legal actions W/B: {result.white_summary.average_legal_actions:.2f} / "
					f"{result.black_summary.average_legal_actions:.2f}"
				),
				(
					f"Avg live branches W/B: {result.white_summary.average_live_branches:.2f} / "
					f"{result.black_summary.average_live_branches:.2f}"
				),
			]
			line_y = dialog_rect.y + 124
			max_width = dialog_rect.width - 40
			for line in lines:
				for wrapped_line in self._wrap_text(line, self.tiny_font, max_width, max_lines=2):
					line_surface = self.tiny_font.render(wrapped_line, True, (198, 211, 230))
					self.screen.blit(line_surface, line_surface.get_rect(centerx=dialog_rect.centerx, y=line_y))
					line_y += self.tiny_font.get_linesize() + 4

		hint_surface = self.tiny_font.render("N/Enter: New Game  •  Esc: Menu", True, (174, 190, 213))
		self.screen.blit(
			hint_surface,
			hint_surface.get_rect(centerx=dialog_rect.centerx, bottom=dialog_rect.bottom - 18),
		)

	def draw(self) -> None:
		draw_app_background(self.screen)
		self._draw_header()
		self._draw_mode_buttons()
		self._draw_left_panel()
		self._draw_right_panel()

		board_frame = pygame.Rect(
			self.board_offset_x - 10,
			self.board_offset_y - 10,
			self.board_size + 20,
			self.board_size + 20,
		)
		draw_panel(self.screen, board_frame, fill_color=(27, 35, 49), border_color=(98, 124, 162), radius=16)
		board_surface = self.assets.get_board((self.board_size, self.board_size))
		if board_surface:
			self.screen.blit(board_surface, (self.board_offset_x, self.board_offset_y))
		else:
			self._draw_simple_board()

		self._draw_legal_source_hints()
		self._draw_mode_highlights()
		self._draw_branches()
		self._draw_board_coordinates()
		self._draw_status_bar()
		self._draw_winner_popup()

	def resize(self, screen: pygame.Surface) -> None:
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()

		if self.screen_width < 1220:
			self.left_panel_width = 200
			self.right_panel_width = 230
			self.side_panel_gap = 22
		else:
			self.left_panel_width = 240
			self.right_panel_width = 290
			self.side_panel_gap = 28

		max_board_width = self.screen_width - (
			self.left_panel_width + self.right_panel_width + self.side_panel_gap * 2
		)
		max_board_height = self.screen_height - 184
		target_board = min(624, max_board_width, max_board_height)
		target_board = max(336, target_board)
		self.board_size = (target_board // 8) * 8
		self.square_size = self.board_size // 8

		total_width = self.left_panel_width + self.side_panel_gap + self.board_size + self.side_panel_gap + self.right_panel_width
		# The smallest board can leave the side panels too wide for the window.
		overflow = max(0, total_width - (self.screen_width - 8))
		self.left_panel_width -= overflow // 2
		self.right_panel_width -= overflow - overflow // 2
		total_width -= overflow
		start_x = (self.screen_width - total_width) // 2
		self.board_offset_x = start_x + self.left_panel_width + self.side_panel_gap
		target_y = (self.screen_height - self.board_size) // 2 - 8
		max_y = self.screen_height - self.board_size - 96
		self.board_offset_y = max(88, min(target_y, max_y))
		self.panel_y = self.board_offset_y

		# Title, players and buttons stack above the board; a short window packs them tighter.
		line = self.small_font.get_linesize()
		compact = self.board_offset_y - 58 < 50 + line
		self.title_y, self.subtitle_y = (6, 27) if compact else (16, 50)
		mode_y = max(self.board_offset_y - 58, self.subtitle_y + line + 2)
		button_height = min(44, self.board_offset_y - 14 - mode_y)

		mode_button_width = max(94, min(130, (self.board_size - 32) // 3))
		for button in self.mode_buttons.values():
			button.rect.width = mode_button_width
			button.rect.height = button_height

		mode_total_width = sum(button.rect.width for button in self.mode_buttons.values()) + 16 * 2
		mode_start_x = self.board_offset_x + (self.board_size - mode_total_width) // 2
		x = mode_start_x
		for mode in ("regular", "split", "merge"):
			button = self.mode_buttons[mode]
			button.rect.x = x
			button.rect.y = mode_y
			x += button.rect.width + 16

		# Undo and End Match share one row: stacked, End Match was hidden under the move log.
		right_edge = self.board_offset_x + self.board_size + self.side_panel_gap + self.right_panel_width - 12
		action_width = min(170, (right_edge - (mode_start_x + mode_total_width) - 16) // 2)
		for button in (self.undo_button, self.end_match_button):
			button.rect.size = (action_width, button_height)
			button.rect.y = mode_y
		self.undo_button.rect.x = right_edge - action_width
		self.end_match_button.rect.x = self.undo_button.rect.x - 8 - action_width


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
	menu = MainMenu(screen)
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
				elif action and action.startswith('replay:'):
					# Extract game ID from action
					game_id = int(action.split(':')[1])
					current_screen = 'replay'
					replay_screen = GameReplayScreen(screen, game_id, app_settings)
				
				if past_records_screen:  # Only draw if screen still exists
					past_records_screen.draw()
		
		elif current_screen == 'replay':
			if replay_screen:
				action = replay_screen.handle_events(events)
				if action == 'past_records':
					current_screen = 'past_records'
					replay_screen = None
					past_records_screen = PastRecordsScreen(screen)  # Reload to refresh data
				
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
		
		pygame.display.flip()
		clock.tick(60)
	
	pygame.quit()
