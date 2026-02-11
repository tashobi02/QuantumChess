import pygame
from typing import Optional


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
				print(f"Loaded font: {font.get_name()}")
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
			print(f"Loaded font from file: {font_path}")
			return font
		except Exception as e:
			continue
	
	# Fallback to default
	print(f"Using default font (JetBrains Mono not found)")
	return pygame.font.Font(None, size)


class Button:
	"""Simple clickable button with hover effects."""
	
	def __init__(self, x: int, y: int, width: int, height: int, text: str, font: pygame.font.Font):
		self.rect = pygame.Rect(x, y, width, height)
		self.text = text
		self.font = font
		self.hovered = False
		self.base_color = (60, 60, 80)
		self.hover_color = (80, 80, 120)
		self.text_color = (220, 220, 220)
		
	def draw(self, screen: pygame.Surface) -> None:
		"""Draw the button on screen."""
		color = self.hover_color if self.hovered else self.base_color
		pygame.draw.rect(screen, color, self.rect, border_radius=8)
		pygame.draw.rect(screen, (100, 100, 140), self.rect, width=2, border_radius=8)
		
		text_surface = self.font.render(self.text, True, self.text_color)
		text_rect = text_surface.get_rect(center=self.rect.center)
		screen.blit(text_surface, text_rect)
	
	def update(self, mouse_pos: tuple[int, int]) -> None:
		"""Update hover state based on mouse position."""
		self.hovered = self.rect.collidepoint(mouse_pos)
	
	def is_clicked(self, mouse_pos: tuple[int, int], mouse_pressed: tuple[bool, bool, bool]) -> bool:
		"""Check if button was clicked."""
		return self.rect.collidepoint(mouse_pos) and mouse_pressed[0]


class MainMenu:
	"""Main menu screen with navigation buttons."""
	
	def __init__(self, screen: pygame.Surface):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		
		# Fonts
		self.title_font = load_font(52)
		self.button_font = load_font(34)
		self.subtitle_font = load_font(22)
		
		# Colors
		self.bg_color = (24, 26, 32)
		self.title_color = (200, 200, 255)
		self.subtitle_color = (150, 150, 180)
		
		# Create buttons
		button_width = 300
		button_height = 60
		button_x = (self.screen_width - button_width) // 2
		start_y = 300
		spacing = 80
		
		self.buttons = {
			'new_game': Button(button_x, start_y, button_width, button_height, "New Game", self.button_font),
			'settings': Button(button_x, start_y + spacing, button_width, button_height, "Settings", self.button_font),
			'quit': Button(button_x, start_y + spacing * 2, button_width, button_height, "Quit", self.button_font)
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


class GameScreen:
	"""Placeholder for the actual game screen."""
	
	def __init__(self, screen: pygame.Surface):
		self.screen = screen
		self.font = load_font(34)
		self.small_font = load_font(22)
	
	def handle_events(self, events: list[pygame.event.Event]) -> Optional[str]:
		"""Handle game events."""
		for event in events:
			if event.type == pygame.KEYDOWN:
				if event.key == pygame.K_ESCAPE:
					return 'menu'
		return None
	
	def draw(self) -> None:
		"""Draw the game screen placeholder."""
		self.screen.fill((20, 30, 40))
		
		text = self.font.render("Game Screen (Coming Soon)", True, (200, 200, 200))
		text_rect = text.get_rect(center=(self.screen.get_width() // 2, self.screen.get_height() // 2 - 50))
		self.screen.blit(text, text_rect)
		
		hint = self.small_font.render("Press ESC to return to menu", True, (150, 150, 150))
		hint_rect = hint.get_rect(center=(self.screen.get_width() // 2, self.screen.get_height() // 2 + 50))
		self.screen.blit(hint, hint_rect)


def run_pygame_app() -> None:
	"""Main application entry point."""
	pygame.init()
	screen = pygame.display.set_mode((1280, 720))
	pygame.display.set_caption("Quantum Chess")
	clock = pygame.time.Clock()
	
	# Game state
	current_screen = 'menu'
	menu = MainMenu(screen)
	game = GameScreen(screen)
	
	running = True
	while running:
		events = pygame.event.get()
		
		for event in events:
			if event.type == pygame.QUIT:
				running = False
		
		# Handle current screen
		if current_screen == 'menu':
			action = menu.handle_events(events)
			if action == 'new_game':
				current_screen = 'game'
			elif action == 'settings':
				print("Settings not implemented yet")
			elif action == 'quit':
				running = False
			menu.draw()
		
		elif current_screen == 'game':
			action = game.handle_events(events)
			if action == 'menu':
				current_screen = 'menu'
			game.draw()
		
		pygame.display.flip()
		clock.tick(60)
	
	pygame.quit()
