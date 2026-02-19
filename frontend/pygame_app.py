import pygame
from typing import Optional
from dataclasses import dataclass
from functools import lru_cache
from backend.state import PieceType, Color, Position
from backend.engine import ChessEngine
from backend.database import get_database
from frontend.assets import get_asset_loader
import time


@lru_cache(maxsize=32)
def load_font(size: int) -> pygame.font.Font:
	"""Load JetBrains Mono Nerd Font, fallback to default if not available."""
	# Try to load from system fonts
	font_names = [
		"JetBrainsMono Nerd Font",
		"JetBrainsMono NF",
		"JetBrains Mono",
	]
	
	for font_name in font_names:
		try:
			font = pygame.font.SysFont(font_name, size)
			# Check if we actually got the font we requested
			if font_name.lower() in font.get_name().lower():
				return font
		except Exception as e:
			continue
	
	# Try loading from file path directly
	font_paths = [
		"/home/tashobi_02/.local/share/fonts/JetBrainsMonoNF/JetBrainsMonoNerdFont-Regular.ttf",
		"/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
	]
	
	for font_path in font_paths:
		try:
			font = pygame.font.Font(font_path, size)
			return font
		except Exception as e:
			continue
	
	# Fallback to default
	return pygame.font.Font(None, size)


@dataclass
class AppSettings:
	"""Runtime UI/game settings shared across screens."""
	board_name: str = "blue.png"
	piece_set: str = "cburnett"
	sound_enabled: bool = True


class Button:
	"""Simple clickable button with hover effects."""
	
	def __init__(self, x: int, y: int, width: int, height: int, text: str, font: pygame.font.Font):
		self.rect = pygame.Rect(x, y, width, height)
		self.text = text
		self.font = font
		self.hovered = False
		self.disabled = False
		self.base_color = (60, 60, 80)
		self.hover_color = (80, 80, 120)
		self.disabled_color = (40, 40, 50)
		self.text_color = (220, 220, 220)
		self.disabled_text_color = (100, 100, 110)
		
	def draw(self, screen: pygame.Surface) -> None:
		"""Draw the button on screen."""
		if self.disabled:
			color = self.disabled_color
			text_color = self.disabled_text_color
		else:
			color = self.hover_color if self.hovered else self.base_color
			text_color = self.text_color
			
		pygame.draw.rect(screen, color, self.rect, border_radius=8)
		pygame.draw.rect(screen, (100, 100, 140), self.rect, width=2, border_radius=8)
		
		text_surface = self.font.render(self.text, True, text_color)
		text_rect = text_surface.get_rect(center=self.rect.center)
		screen.blit(text_surface, text_rect)
	
	def update(self, mouse_pos: tuple[int, int]) -> None:
		"""Update hover state based on mouse position."""
		if not self.disabled:
			self.hovered = self.rect.collidepoint(mouse_pos)
		else:
			self.hovered = False
	
	def is_clicked(self, mouse_pos: tuple[int, int], mouse_pressed: tuple[bool, bool, bool]) -> bool:
		"""Check if button was clicked."""
		if self.disabled:
			return False
		return self.rect.collidepoint(mouse_pos) and mouse_pressed[0]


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
		overlay.fill((0, 0, 0, 180))
		self.screen.blit(overlay, (0, 0))
		
		# Dialog background
		dialog_rect = pygame.Rect(self.x, self.y, self.width, self.height)
		pygame.draw.rect(self.screen, (40, 45, 55), dialog_rect, border_radius=12)
		pygame.draw.rect(self.screen, (100, 110, 130), dialog_rect, width=3, border_radius=12)
		
		# Title
		title_text = self.font.render("Choose Promotion Piece", True, (220, 220, 220))
		title_rect = title_text.get_rect(centerx=self.x + self.width // 2, top=self.y + 20)
		self.screen.blit(title_text, title_rect)
		
		# Draw piece options
		for i, (piece_type, rect) in enumerate(zip(self.piece_types, self.piece_rects)):
			# Highlight if hovered
			if i == self.hovered_index:
				highlight = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
				highlight.fill((100, 150, 255, 100))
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
			mouse_pos = event.pos
			mouse_pressed = pygame.mouse.get_pressed()
			if self.new_game_button.is_clicked(mouse_pos, mouse_pressed):
				return 'new_game'
			elif self.menu_button.is_clicked(mouse_pos, mouse_pressed):
				return 'menu'
		
		return None

	def draw(self) -> None:
		"""Draw the victory screen."""
		# Semi-transparent overlay
		overlay = pygame.Surface((self.screen.get_width(), self.screen.get_height()), pygame.SRCALPHA)
		overlay.fill((0, 0, 0, 200))
		self.screen.blit(overlay, (0, 0))
		
		# Dialog background with gradient effect
		dialog_rect = pygame.Rect(self.x, self.y, self.width, self.height)
		pygame.draw.rect(self.screen, (45, 50, 60), dialog_rect, border_radius=15)
		pygame.draw.rect(self.screen, (120, 130, 150), dialog_rect, width=4, border_radius=15)
		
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
		duration_surface = self.info_font.render(duration_text, True, (180, 190, 210))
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
		self.title_font = load_font(56)
		self.button_font = load_font(36)
		self.subtitle_font = load_font(24)
		
		# Colors
		self.bg_color = (24, 26, 32)
		self.title_color = (200, 200, 255)
		self.subtitle_color = (150, 150, 180)
		
		# Create buttons
		button_width = 300
		button_height = 60
		button_x = (self.screen_width - button_width) // 2
		start_y = 280
		spacing = 75
		
		self.buttons = {
			'new_game': Button(button_x, start_y, button_width, button_height, "New Game", self.button_font),
			'past_records': Button(button_x, start_y + spacing, button_width, button_height, "Past Records", self.button_font),
			'settings': Button(button_x, start_y + spacing * 2, button_width, button_height, "Settings", self.button_font),
			'quit': Button(button_x, start_y + spacing * 3, button_width, button_height, "Quit", self.button_font)
		}
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle menu events and return action if button clicked."""
		mouse_pos = pygame.mouse.get_pos()
		mouse_pressed = pygame.mouse.get_pressed()
		
		for button_name, button in self.buttons.items():
			button.update(mouse_pos)
			if button.is_clicked(mouse_pos, mouse_pressed):
				return button_name
		
		return None

	def draw(self) -> None:
		"""Draw the main menu."""
		self.screen.fill(self.bg_color)
		
		# Draw title
		title_text = self.title_font.render("QUANTUM CHESS", True, self.title_color)
		title_rect = title_text.get_rect(center=(self.screen_width // 2, 150))
		self.screen.blit(title_text, title_rect)
		
		# Draw subtitle
		subtitle_text = self.subtitle_font.render("A Stochastic Chess Simulation", True, self.subtitle_color)
		subtitle_rect = subtitle_text.get_rect(center=(self.screen_width // 2, 200))
		self.screen.blit(subtitle_text, subtitle_rect)
		
		# Draw buttons
		for button in self.buttons.values():
			button.draw(self.screen)
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the menu when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# Recalculate button positions
		button_width = 300
		button_height = 60
		button_x = (self.screen_width - button_width) // 2
		start_y = 280
		spacing = 75
		
		button_positions = {
			'new_game': start_y,
			'past_records': start_y + spacing,
			'settings': start_y + spacing * 2,
			'quit': start_y + spacing * 3
		}
		
		for button_name, y_pos in button_positions.items():
			self.buttons[button_name].rect.x = button_x
			self.buttons[button_name].rect.y = y_pos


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

		self.bg_color = (24, 26, 32)
		self.title_color = (200, 210, 255)
		self.label_color = (170, 180, 205)
		self.value_color = (220, 220, 230)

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
		mouse_pressed = pygame.mouse.get_pressed()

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
				if self.back_button.is_clicked(mouse_pos, mouse_pressed):
					return "menu"
				if self.sound_button.is_clicked(mouse_pos, mouse_pressed):
					self.settings.sound_enabled = not self.settings.sound_enabled
					self._refresh_labels()
				elif self.board_prev_button.is_clicked(mouse_pos, mouse_pressed):
					self.board_index = (self.board_index - 1) % len(self.available_boards)
					self._refresh_labels()
				elif self.board_next_button.is_clicked(mouse_pos, mouse_pressed):
					self.board_index = (self.board_index + 1) % len(self.available_boards)
					self._refresh_labels()
				elif self.piece_prev_button.is_clicked(mouse_pos, mouse_pressed):
					self.piece_index = (self.piece_index - 1) % len(self.available_piece_sets)
					self._refresh_labels()
				elif self.piece_next_button.is_clicked(mouse_pos, mouse_pressed):
					self.piece_index = (self.piece_index + 1) % len(self.available_piece_sets)
					self._refresh_labels()

		return None

	def draw(self) -> None:
		self.screen.fill(self.bg_color)

		title = self.title_font.render("Settings", True, self.title_color)
		title_rect = title.get_rect(center=(self.screen_width // 2, 110))
		self.screen.blit(title, title_rect)

		board_label = self.label_font.render("Board Theme", True, self.label_color)
		piece_label = self.label_font.render("Piece Set", True, self.label_color)
		board_value = self.value_font.render(self.settings.board_name, True, self.value_color)
		piece_value = self.value_font.render(self.settings.piece_set, True, self.value_color)

		board_y = 250
		piece_y = 380
		center_x = self.screen_width // 2

		self.screen.blit(board_label, board_label.get_rect(center=(center_x, board_y - 55)))
		self.screen.blit(board_value, board_value.get_rect(center=(center_x, board_y)))
		self.screen.blit(piece_label, piece_label.get_rect(center=(center_x, piece_y - 55)))
		self.screen.blit(piece_value, piece_value.get_rect(center=(center_x, piece_y)))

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
		board_y = 250
		piece_y = 380

		self.back_button.rect.x = 40
		self.back_button.rect.y = 40

		self.board_prev_button.rect.x = center_x - 220
		self.board_prev_button.rect.y = board_y - 30
		self.board_next_button.rect.x = center_x + 150
		self.board_next_button.rect.y = board_y - 30

		self.piece_prev_button.rect.x = center_x - 220
		self.piece_prev_button.rect.y = piece_y - 30
		self.piece_next_button.rect.x = center_x + 150
		self.piece_next_button.rect.y = piece_y - 30

		self.sound_button.rect.x = center_x - 140
		self.sound_button.rect.y = 500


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
		self.bg_color = (24, 26, 32)
		self.panel_color = (35, 38, 45)
		self.hover_color = (50, 55, 65)
		self.selected_color = (60, 70, 90)
		
		# Load games from database
		self.db = get_database()
		self.games = self.db.get_recent_games(limit=50)
		
		# UI state
		self.scroll_offset = 0
		self.selected_game_index = None
		self.hovered_index = None
		
		# Game list panel
		self.list_panel_width = 900
		self.list_panel_height = 700
		self.list_panel_x = (self.screen_width - self.list_panel_width) // 2
		self.list_panel_y = 140
		
		# Game row height
		self.row_height = 80
		self.visible_rows = (self.list_panel_height - 60) // self.row_height
		
		# Buttons
		self.back_button = Button(50, 50, 150, 50, "← Back", self.font)
		self.view_button = Button(self.screen_width - 200, 50, 150, 50, "View Replay", self.font)
		self.view_button.disabled = True
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle past records screen events."""
		mouse_pos = pygame.mouse.get_pos()
		mouse_pressed = pygame.mouse.get_pressed()
		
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
					if self.back_button.is_clicked(mouse_pos, mouse_pressed):
						return 'menu'
					
					if self.view_button.is_clicked(mouse_pos, mouse_pressed) and self.selected_game_index is not None:
						return f'replay:{self.games[self.selected_game_index]["id"]}'
					
					# Check if clicked on a game row
					clicked_index = self._get_clicked_game_index(mouse_pos)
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
		self.screen.fill(self.bg_color)
		
		# Draw title
		title = "Past Game Records"
		title_surface = self.title_font.render(title, True, (200, 210, 255))
		title_rect = title_surface.get_rect(center=(self.screen_width // 2, 80))
		self.screen.blit(title_surface, title_rect)
		
		# Draw buttons
		self.back_button.draw(self.screen)
		self.view_button.draw(self.screen)
		
		# Draw list panel
		list_rect = pygame.Rect(self.list_panel_x, self.list_panel_y, self.list_panel_width, self.list_panel_height)
		pygame.draw.rect(self.screen, self.panel_color, list_rect, border_radius=10)
		pygame.draw.rect(self.screen, (80, 90, 105), list_rect, width=2, border_radius=10)
		
		# Draw column headers
		header_y = self.list_panel_y + 10
		header_font = load_font(18)
		headers = [
			("Game #", 50),
			("Players", 200),
			("Winner", 550),
			("Moves", 720),
			("Duration", 800)
		]
		
		for header_text, x_offset in headers:
			header_surface = header_font.render(header_text, True, (150, 160, 180))
			self.screen.blit(header_surface, (self.list_panel_x + x_offset, header_y))
		
		# Draw separator line
		pygame.draw.line(self.screen, (80, 90, 105),
		                (self.list_panel_x + 10, self.list_panel_y + 50),
		                (self.list_panel_x + self.list_panel_width - 10, self.list_panel_y + 50), 2)
		
		# Draw games
		if not self.games:
			no_games_text = "No games found. Play some games to see them here!"
			text_surface = self.font.render(no_games_text, True, (150, 150, 150))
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
			if len(players) > 45:
				players = players[:42] + "..."
			
			# Draw game data
			data_y = y + 30
			data = [
				(game_id, 50, (220, 220, 230)),
				(players, 200, (200, 200, 210)),
				(winner, 550, (255, 215, 0) if game['result_type'] == 'checkmate' else (180, 180, 190)),
				(moves, 720, (180, 180, 190)),
				(duration, 800, (180, 180, 190))
			]
			
			for text, x_offset, color in data:
				text_surface = self.small_font.render(text, True, color)
				self.screen.blit(text_surface, (self.list_panel_x + x_offset, data_y))
			
			# Draw result type (checkmate, stalemate, etc.)
			if game['result_type']:
				result_surface = load_font(12).render(game['result_type'], True, (120, 120, 130))
				self.screen.blit(result_surface, (self.list_panel_x + 550, data_y + 20))
		
		# Clear clipping
		self.screen.set_clip(None)
		
		# Draw scroll indicator if needed
		if len(self.games) > self.visible_rows:
			scroll_pct = self.scroll_offset / max(1, len(self.games) - self.visible_rows)
			indicator_height = max(30, (self.visible_rows / len(self.games)) * (self.list_panel_height - 60))
			indicator_y = self.list_panel_y + 60 + scroll_pct * (self.list_panel_height - 60 - indicator_height)
			
			scroll_rect = pygame.Rect(self.list_panel_x + self.list_panel_width - 15, indicator_y, 10, indicator_height)
			pygame.draw.rect(self.screen, (100, 110, 130), scroll_rect, border_radius=5)
		
		# Draw game count
		count_text = f"Showing {min(len(self.games), self.visible_rows)} of {len(self.games)} games"
		count_surface = self.small_font.render(count_text, True, (130, 130, 140))
		self.screen.blit(count_surface, (self.list_panel_x + 10, self.screen_height - 60))
	
	def resize(self, screen: pygame.Surface) -> None:
		"""Resize the past records screen when window dimensions change."""
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# Recalculate panel dimensions and positions
		self.list_panel_x = (self.screen_width - self.list_panel_width) // 2
		
		# Update button positions
		self.back_button.rect.x = 50
		self.back_button.rect.y = 50
		self.view_button.rect.x = self.screen_width - 200
		self.view_button.rect.y = 50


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
		self.bg_color = (28, 30, 36)
		self.panel_color = (35, 38, 45)
		self.highlight_color = (60, 70, 90)
		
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
		
		# Board configuration - centered with room for move panel
		self.board_size = 640
		self.square_size = self.board_size // 8
		
		# Move list panel
		self.move_panel_width = 300
		self.move_panel_height = self.board_size
		
		# Center board and move panel together
		total_width = self.board_size + 20 + self.move_panel_width
		self.board_offset_x = (self.screen_width - total_width) // 2
		self.board_offset_y = 180
		self.move_panel_x = self.board_offset_x + self.board_size + 20
		self.move_panel_y = self.board_offset_y
		
		# Control buttons
		button_y = self.board_offset_y + self.board_size + 20
		button_width = 130
		button_spacing = 10
		total_width = button_width * 4 + button_spacing * 3
		start_x = (self.screen_width - total_width) // 2
		
		self.back_button = Button(50, 50, 150, 50, "← Back", self.font)
		self.first_button = Button(start_x, button_y, button_width, 50, "⏮ First", self.font)
		self.prev_button = Button(start_x + button_width + button_spacing, button_y, button_width, 50, "◀ Previous", self.font)
		self.next_button = Button(start_x + (button_width + button_spacing) * 2, button_y, button_width, 50, "Next ▶", self.font)
		self.last_button = Button(start_x + (button_width + button_spacing) * 3, button_y, button_width, 50, "Last ⏭", self.font)
		
		self._update_button_states()
	
	def _validate_and_filter_moves(self, all_moves: list) -> list:
		"""Validate moves and return only those that can be successfully applied."""
		if not all_moves:
			return []
		
		# Test apply all moves and keep only successful ones
		test_engine = ChessEngine()
		valid_moves = []
		
		for i, move in enumerate(all_moves):
			try:
				from_pos = Position.from_algebraic(move['from_pos'])
				to_pos = Position.from_algebraic(move['to_pos'])
				
				# Try to make the move
				success = test_engine.make_move(from_pos, to_pos)
				
				if success:
					# Handle promotion if needed
					if test_engine.promotion_pending:
						test_engine.promote_pawn(PieceType.QUEEN)
						test_engine.board.turn = Color.BLACK if test_engine.board.turn == Color.WHITE else Color.WHITE
						test_engine.board.is_check = test_engine.is_in_check(test_engine.board.turn)
						test_engine.board.is_checkmate = test_engine.is_checkmate(test_engine.board.turn)
					
					valid_moves.append(move)
			except Exception:
				# Skip invalid moves silently
				pass
		
		if len(valid_moves) < len(all_moves):
			skipped = len(all_moves) - len(valid_moves)
			print(f"Info: Loaded {len(valid_moves)} valid moves (skipped {skipped} invalid)")
		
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
			
			# Handle promotion if needed
			if self.engine.promotion_pending:
				self.engine.promote_pawn(PieceType.QUEEN)
				self.engine.board.turn = Color.BLACK if self.engine.board.turn == Color.WHITE else Color.WHITE
				self.engine.board.is_check = self.engine.is_in_check(self.engine.board.turn)
				self.engine.board.is_checkmate = self.engine.is_checkmate(self.engine.board.turn)
			
			# Save last move for highlighting
			if i == self.current_move_index - 1:
				self.last_move_from = from_pos
				self.last_move_to = to_pos
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle replay screen events."""
		mouse_pos = pygame.mouse.get_pos()
		mouse_pressed = pygame.mouse.get_pressed()
		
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
				if self.back_button.is_clicked(mouse_pos, mouse_pressed):
					return 'past_records'
				elif self.first_button.is_clicked(mouse_pos, mouse_pressed) and not self.first_button.disabled:
					self.current_move_index = 0
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.prev_button.is_clicked(mouse_pos, mouse_pressed) and not self.prev_button.disabled:
					self.current_move_index -= 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.next_button.is_clicked(mouse_pos, mouse_pressed) and not self.next_button.disabled:
					self.current_move_index += 1
					self._apply_moves_up_to_index()
					self._update_button_states()
				elif self.last_button.is_clicked(mouse_pos, mouse_pressed) and not self.last_button.disabled:
					self.current_move_index = self.max_moves
					self._apply_moves_up_to_index()
					self._update_button_states()
		
		return None
	
	def draw(self) -> None:
		"""Draw the replay screen."""
		self.screen.fill(self.bg_color)
		
		# Draw title
		title = f"Game #{self.game_id} Replay"
		title_surface = self.title_font.render(title, True, (200, 210, 255))
		title_rect = title_surface.get_rect(center=(self.screen_width // 2, 40))
		self.screen.blit(title_surface, title_rect)
		
		# Draw game info
		info_y = 75
		white_player = self.game_data['white_player']
		black_player = self.game_data['black_player']
		winner = self.game_data['winner'].capitalize() if self.game_data['winner'] else 'Draw'
		
		info_text = f"{white_player} (White) vs {black_player} (Black) • Winner: {winner}"
		info_surface = self.small_font.render(info_text, True, (180, 190, 210))
		info_rect = info_surface.get_rect(center=(self.screen_width // 2, info_y))
		self.screen.blit(info_surface, info_rect)
		
		# Draw current position info
		position_y = 110
		current_turn = "White" if self.engine.board.turn == Color.WHITE else "Black"
		if self.current_move_index == 0:
			position_text = "Starting Position"
		elif self.current_move_index >= self.max_moves:
			position_text = "Final Position"
		else:
			last_move = self.moves[self.current_move_index - 1] if self.current_move_index > 0 else None
			if last_move:
				position_text = f"After Move {self.current_move_index}: {last_move['notation']} • Turn: {current_turn}"
			else:
				position_text = f"Position {self.current_move_index} • Turn: {current_turn}"
		
		position_surface = self.font.render(position_text, True, (220, 220, 230))
		position_rect = position_surface.get_rect(center=(self.screen_width // 2, position_y))
		self.screen.blit(position_surface, position_rect)
		
		# Draw buttons
		self.back_button.draw(self.screen)
		self.first_button.draw(self.screen)
		self.prev_button.draw(self.screen)
		self.next_button.draw(self.screen)
		self.last_button.draw(self.screen)
		
		# Draw board background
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
		counter_surface = self.font.render(move_counter, True, (200, 200, 210))
		counter_rect = counter_surface.get_rect(center=(self.screen_width // 2, self.board_offset_y + self.board_size + 90))
		self.screen.blit(counter_surface, counter_rect)
	
	def _draw_move_panel(self):
		"""Draw the move list panel."""
		# Draw panel background
		panel_rect = pygame.Rect(self.move_panel_x, self.move_panel_y, self.move_panel_width, self.move_panel_height)
		pygame.draw.rect(self.screen, self.panel_color, panel_rect, border_radius=10)
		pygame.draw.rect(self.screen, (80, 90, 105), panel_rect, width=2, border_radius=10)
		
		# Draw title
		title = "Move History"
		title_surface = load_font(26).render(title, True, (180, 180, 200))
		title_rect = title_surface.get_rect(centerx=self.move_panel_x + self.move_panel_width // 2, top=self.move_panel_y + 10)
		self.screen.blit(title_surface, title_rect)
		
		# Check if there are no valid moves
		if not self.moves:
			no_moves_text = "No valid moves to replay"
			no_moves_surface = self.small_font.render(no_moves_text, True, (150, 150, 150))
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
				pygame.draw.rect(self.screen, (60, 70, 90), highlight_rect, border_radius=3)
			
			# Format move number and notation
			move_num = i + 1
			color_text = "White" if move['color'] == 'white' else "Black"
			notation = move['notation']
			check_mark = " ✓" if move['is_checkmate'] else (" +" if move['is_check'] else "")
			
			# Draw move
			move_text = f"{move_num}. {color_text}: {notation}{check_mark}"
			text_color = (240, 240, 240) if i < self.current_move_index else (150, 150, 150)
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
			y = self.board_offset_y + self.board_size + 10
			label = coord_font.render(file, True, (150, 150, 160))
			label_rect = label.get_rect(center=(x, y))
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
		light_color = (240, 217, 181)
		dark_color = (181, 136, 99)
		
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
		
		# Recalculate board and panel positions (centered together)
		total_width = self.board_size + 20 + self.move_panel_width
		self.board_offset_x = (self.screen_width - total_width) // 2
		self.move_panel_x = self.board_offset_x + self.board_size + 20
		
		# Recalculate button positions
		button_width = 130
		button_spacing = 10
		total_button_width = button_width * 4 + button_spacing * 3
		start_x = (self.screen_width - total_button_width) // 2
		button_y = self.board_offset_y + self.board_size + 20
		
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
		self.bg_color = (28, 30, 36)
		self.panel_color = (35, 38, 45)
		self.panel_border_color = (60, 65, 75)
		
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
		mouse_pressed = pygame.mouse.get_pressed()
		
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
					if self.undo_button.is_clicked(mouse_pos, mouse_pressed):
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
		
		self.screen.fill(self.bg_color)
		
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
		title_surface = self.title_font.render(title, True, (200, 210, 255))
		title_rect = title_surface.get_rect(centerx=self.screen_width // 2, top=20)
		self.screen.blit(title_surface, title_rect)
	
	def _draw_captured_pieces_panel(self, color: Color, x: int, y: int) -> None:
		"""Draw panel showing captured pieces."""
		# Draw panel background
		panel_rect = pygame.Rect(x, y, self.panel_width, self.panel_height)
		pygame.draw.rect(self.screen, self.panel_color, panel_rect, border_radius=10)
		pygame.draw.rect(self.screen, self.panel_border_color, panel_rect, width=2, border_radius=10)
		
		# Title
		title = f"{color.value.capitalize()} Captured"
		title_surface = self.small_font.render(title, True, (180, 180, 200))
		title_rect = title_surface.get_rect(centerx=x + self.panel_width // 2, top=y + 15)
		self.screen.blit(title_surface, title_rect)
		
		# Draw captured pieces
		captured = self.engine.board.captured_pieces[color]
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
		status_y = self.screen_height - 40
		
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
		self.screen.blit(status_surface, status_rect)
		
		# Hint
		hint = self.small_font.render("ESC: Menu", True, (130, 130, 140))
		hint_rect = hint.get_rect(midbottom=(self.screen_width // 2, self.screen_height - 10))
		self.screen.blit(hint, hint_rect)
	
	def _draw_simple_board(self) -> None:
		"""Draw a simple fallback chess board."""
		light_color = (240, 217, 181)
		dark_color = (181, 136, 99)
		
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
		
		# Draw semi-transparent circle
		circle_surface = pygame.Surface((self.square_size, self.square_size), pygame.SRCALPHA)
		pygame.draw.circle(circle_surface, (100, 200, 100, 120), 
		                  (self.square_size // 2, self.square_size // 2), 15)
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
		timer_surface = self.small_font.render(timer_text, True, (200, 210, 220))
		timer_rect = timer_surface.get_rect(topright=(self.screen_width - 30, 20))
		
		# Draw background panel
		padding = 10
		bg_rect = pygame.Rect(
			timer_rect.left - padding,
			timer_rect.top - padding,
			timer_rect.width + padding * 2,
			timer_rect.height + padding * 2
		)
		pygame.draw.rect(self.screen, (40, 45, 55), bg_rect, border_radius=8)
		pygame.draw.rect(self.screen, (80, 90, 105), bg_rect, width=2, border_radius=8)
		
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
		pygame.draw.rect(self.screen, self.panel_color, panel_rect, border_radius=10)
		pygame.draw.rect(self.screen, self.panel_border_color, panel_rect, width=2, border_radius=10)
		
		# Title
		title = "Move History"
		title_surface = self.small_font.render(title, True, (180, 180, 200))
		title_rect = title_surface.get_rect(
			centerx=self.right_panel_x + self.panel_width // 2,
			top=self.move_history_y + 10
		)
		self.screen.blit(title_surface, title_rect)
		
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
	app_settings = AppSettings()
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
	game = None
	past_records_screen = None
	replay_screen = None

	def resize_active_screen() -> None:
		"""Resize whichever screen is currently active."""
		nonlocal screen
		if current_screen == 'menu' and menu:
			menu.resize(screen)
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
				current_screen = 'game'
				game = GameScreen(screen, app_settings)  # Create new game
			elif action == 'past_records':
				current_screen = 'past_records'
				past_records_screen = PastRecordsScreen(screen)
			elif action == 'settings':
				current_screen = 'settings'
				settings_screen = SettingsScreen(screen, app_settings)
			elif action == 'quit':
				running = False
			menu.draw()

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
					current_screen = 'menu'
					game = None  # Clear game state
				elif action == 'new_game':
					game = GameScreen(screen, app_settings)  # Start a new game
				
				if game:  # Only draw if game still exists
					game.draw()
		
		pygame.display.flip()
		clock.tick(60)
	
	pygame.quit()
