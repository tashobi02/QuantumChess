import pygame
from typing import Optional, List
from backend.state import PieceType, Color
import time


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
		self.font = load_font(20)
		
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


class VictoryScreen:
	"""Victory screen shown when the game ends in checkmate."""
	
	def __init__(self, screen: pygame.Surface, winner_color: Color, game_duration: str):
		self.screen = screen
		self.winner_color = winner_color
		self.game_duration = game_duration
		self.title_font = load_font(64)
		self.subtitle_font = load_font(36)
		self.button_font = load_font(28)
		self.info_font = load_font(22)
		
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
	"""Chess game screen with board and pieces."""
	
	def __init__(self, screen: pygame.Surface):
		self.screen = screen
		self.screen_width = screen.get_width()
		self.screen_height = screen.get_height()
		self.font = load_font(28)
		self.small_font = load_font(18)
		self.title_font = load_font(32)
		
		# Initialize chess engine and assets
		from backend.engine import ChessEngine
		from frontend.assets import get_asset_loader
		
		self.engine = ChessEngine()
		self.assets = get_asset_loader()
		
		# Load Lichess assets
		self.assets.load_board("blue.png")
		self.assets.load_pieces("cburnett")
		self.assets.load_sounds()
		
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
		
		# Colors
		self.bg_color = (28, 30, 36)
		self.panel_color = (35, 38, 45)
		self.panel_border_color = (60, 65, 75)
	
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
						
						# Check for checkmate and show victory screen
						if self.engine.board.is_checkmate:
							self.game_end_time = time.time()
							winner = Color.WHITE if self.engine.board.turn == Color.BLACK else Color.BLACK
							self.victory_screen = VictoryScreen(self.screen, winner, self._format_game_duration())
							self.assets.play_sound('checkmate')
						elif self.engine.board.is_check:
							self.assets.play_sound('check')
						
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
							success = self.engine.make_move(self.selected_pos, clicked_pos)
							
							if success:
								# Check if promotion is pending
								if self.engine.promotion_pending:
									piece, pos = self.engine.promotion_pending
									self.promotion_dialog = PromotionDialog(self.screen, piece.color, self.assets)
								else:
									# Check for checkmate and show victory screen
									if self.engine.board.is_checkmate:
										self.game_end_time = time.time()
										winner = Color.WHITE if self.engine.board.turn == Color.BLACK else Color.BLACK
										self.victory_screen = VictoryScreen(self.screen, winner, self._format_game_duration())
										self.assets.play_sound('checkmate')
									elif self.engine.board.is_check:
										self.assets.play_sound('check')
									elif target_piece:
										self.assets.play_sound('capture')
									else:
										self.assets.play_sound('move')
							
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
				sprite = self.assets.get_piece_sprite(
					piece.piece_type,
					piece.color,
					(self.square_size, self.square_size)
				)
				
				if sprite:
					x = self.board_offset_x + pos.col * self.square_size
					y = self.board_offset_y + pos.row * self.square_size
					self.screen.blit(sprite, (x, y))
		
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
		
		status_surface = self.font.render(status_text, True, color)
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


def run_pygame_app() -> None:
	"""Main application entry point."""
	pygame.init()
	screen = pygame.display.set_mode((1920, 1080))
	pygame.display.set_caption("Quantum Chess")
	clock = pygame.time.Clock()
	
	# Game state
	current_screen = 'menu'
	menu = MainMenu(screen)
	game = None
	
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
				game = GameScreen(screen)  # Create new game
			elif action == 'settings':
				print("Settings not implemented yet")
			elif action == 'quit':
				running = False
			menu.draw()
		
		elif current_screen == 'game':
			if game:
				action = game.handle_events(events)
				if action == 'menu':
					current_screen = 'menu'
					game = None  # Clear game state
				elif action == 'new_game':
					game = GameScreen(screen)  # Start a new game
				
				if game:  # Only draw if game still exists
					game.draw()
		
		pygame.display.flip()
		clock.tick(60)
	
	pygame.quit()
