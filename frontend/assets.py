"""Asset loader for chess pieces and boards using Lichess assets."""

import pygame
from pathlib import Path
from typing import Dict, Optional
from collections import OrderedDict
from backend.state import PieceType, Color
from frontend.ui import theme
import io


class AssetLoader:
	"""Load and manage chess sprites from the Lichess assets directory."""
	
	def __init__(self):
		self.assets_dir = Path(__file__).parent.parent / "assets" / "fromLichess"
		
		# Loaded assets
		self.board_image: Optional[pygame.Surface] = None
		self.piece_sprites: Dict[tuple[PieceType, Color], pygame.Surface] = {}
		self.sounds: Dict[str, Optional[pygame.mixer.Sound]] = {}
		self.scaled_board_cache: OrderedDict[tuple[int, int], pygame.Surface] = OrderedDict()
		self.scaled_piece_cache: OrderedDict[tuple[PieceType, Color, int, int], pygame.Surface] = OrderedDict()
		self.max_scaled_boards = 32
		self.max_scaled_pieces = 512
		
		# Piece set mapping (Lichess naming convention)
		self.piece_file_mapping = {
			PieceType.KING: 'K',
			PieceType.QUEEN: 'Q',
			PieceType.ROOK: 'R',
			PieceType.BISHOP: 'B',
			PieceType.KNIGHT: 'N',
			PieceType.PAWN: 'P',
		}
		
		# Current piece set and board style
		self.current_piece_set = "cburnett"
		self.current_board = "blue.png"
	
	def load_board(self, board_name: str = "blue.png") -> pygame.Surface:
		"""Load a chess board image from Lichess assets."""
		self.current_board = board_name
		self.scaled_board_cache.clear()
		board_path = self.assets_dir / "images" / "board" / board_name
		
		if not board_path.exists():
			print(f"Board not found: {board_path}, generating simple board")
		else:
			try:
				self.board_image = pygame.image.load(str(board_path)).convert()
				print(f"Loaded board: {board_name}")
				return self.board_image
			except Exception as e:
				print(f"Error loading board {board_path}: {e}")
		
		# Stored, so that get_board() does not keep returning the previously loaded board.
		self.board_image = self._generate_simple_board(640, 640)
		return self.board_image
	
	def _generate_simple_board(self, width: int, height: int) -> pygame.Surface:
		"""Generate a simple chess board if asset not found."""
		surface = pygame.Surface((width, height))
		square_size = width // 8
		
		# Lichess blue theme colors
		light_color = (240, 217, 181)  # Light square
		dark_color = (181, 136, 99)    # Dark square
		
		for row in range(8):
			for col in range(8):
				color = light_color if (row + col) % 2 == 0 else dark_color
				x = col * square_size
				y = row * square_size
				pygame.draw.rect(surface, color, (x, y, square_size, square_size))
		
		return surface
	
	def load_pieces(self, piece_set: str = "cburnett") -> None:
		"""Load chess piece sprites from Lichess individual SVG files."""
		self.current_piece_set = piece_set
		self.scaled_piece_cache.clear()
		piece_dir = self.assets_dir / "piece" / piece_set
		
		if not piece_dir.exists():
			print(f"Piece set not found: {piece_set}, using fallback")
			piece_dir = self.assets_dir / "piece" / "cburnett"
		
		# Try to import cairosvg for SVG support
		try:
			import cairosvg
			svg_support = True
		except (ImportError, OSError) as error:  # OSError: the Cairo system library is missing
			print(f"Warning: piece images can't be drawn, using circles with letters: {error}")
			print("Install cairosvg and the Cairo library, see Troubleshooting in README.md.")
			svg_support = False
		
		# Load each piece for both colors
		for piece_type, piece_char in self.piece_file_mapping.items():
			for color in [Color.WHITE, Color.BLACK]:
				color_char = 'w' if color == Color.WHITE else 'b'
				filename = f"{color_char}{piece_char}.svg"
				piece_path = piece_dir / filename
				
				if piece_path.exists():
					try:
						if svg_support:
							# Convert SVG to PNG in memory
							png_data = cairosvg.svg2png(url=str(piece_path), output_width=128, output_height=128)
							png_io = io.BytesIO(png_data)
							piece_surface = pygame.image.load(png_io).convert_alpha()
						else:
							# Fallback: create colored placeholder
							piece_surface = self._create_placeholder_piece(piece_type, color)
						
						self.piece_sprites[(piece_type, color)] = piece_surface
						
					except Exception as e:
						print(f"Error loading {filename}: {e}")
						self.piece_sprites[(piece_type, color)] = self._create_placeholder_piece(piece_type, color)
				else:
					print(f"Piece file not found: {piece_path}")
					self.piece_sprites[(piece_type, color)] = self._create_placeholder_piece(piece_type, color)
		
		print(f"Loaded {len(self.piece_sprites)} piece sprites from '{piece_set}' set")
	
	def _create_placeholder_piece(self, piece_type: PieceType, color: Color) -> pygame.Surface:
		"""Create a disc with the piece's letter when assets can't be loaded."""
		size, center = 512, (256, 256)
		fill, ink = (theme.CHALK, theme.INK) if color == Color.WHITE else (theme.INK, theme.CHALK)
		surface = pygame.Surface((size, size), pygame.SRCALPHA)
		# The outer ring has the fill colour, so that the disc stands out on light and dark squares.
		for radius, ring in ((204, fill), (196, ink), (180, fill)):
			pygame.draw.circle(surface, ring, center, radius)
		letter = theme.load_font(theme.TextStyle("semi", 260)).render(self.piece_file_mapping[piece_type], True, ink)
		box = letter.get_bounding_rect()
		surface.blit(letter, (center[0] - box.centerx, center[1] - box.centery))
		return pygame.transform.smoothscale(surface, (128, 128))
	
	def load_sounds(self) -> None:
		"""Load sound effects from Lichess assets."""
		if not pygame.mixer.get_init():
			print("Pygame mixer not initialized, skipping sound loading")
			return
		
		sound_dir = self.assets_dir / "sound" / "standard"
		
		# Note: Check and Checkmate files in Lichess are placeholders pointing to Silence.ogg
		# We'll use alternative sounds or load them from parent directory
		sound_files = {
			'move': 'Move',
			'capture': 'Capture',
			'select': 'Select',
		}
		
		# Special handling for check and checkmate
		sound_files_special = {
			'check': ['Error', 'GenericNotify'],  # Fallback options
			'checkmate': ['LowTime', 'GenericNotify'],  # Fallback options
		}
		
		# Load standard sounds
		for sound_name, filename_base in sound_files.items():
			# Try OGG first, then MP3 as fallback
			for ext in ['.ogg', '.mp3']:
				sound_path = sound_dir / (filename_base + ext)
				if sound_path.exists():
					try:
						# Check file size to avoid loading placeholder files
						if sound_path.stat().st_size < 100:  # Too small to be a real sound
							continue
						self.sounds[sound_name] = pygame.mixer.Sound(str(sound_path))
						break  # Successfully loaded, no need to try other format
					except Exception as e:
						continue
			
			# If no format worked, set to None
			if sound_name not in self.sounds:
				self.sounds[sound_name] = None
		
		# Load special sounds with fallbacks
		for sound_name, filename_bases in sound_files_special.items():
			loaded = False
			for filename_base in filename_bases:
				for ext in ['.ogg', '.mp3']:
					sound_path = sound_dir / (filename_base + ext)
					if sound_path.exists():
						try:
							# Check file size to avoid loading placeholder files
							if sound_path.stat().st_size < 100:
								continue
							self.sounds[sound_name] = pygame.mixer.Sound(str(sound_path))
							loaded = True
							break
						except Exception as e:
							continue
				if loaded:
					break
			
			# If no format worked, set to None
			if sound_name not in self.sounds:
				self.sounds[sound_name] = None
		
		loaded_count = len([s for s in self.sounds.values() if s])
		total_count = len(sound_files) + len(sound_files_special)
		if loaded_count > 0:
			print(f"Loaded {loaded_count}/{total_count} sounds")
		else:
			print("Warning: No sounds were loaded successfully")
	
	def play_sound(self, sound_name: str) -> None:
		"""Play a sound effect."""
		sound = self.sounds.get(sound_name)
		if sound:
			try:
				sound.play()
			except Exception as e:
				print(f"Error playing sound '{sound_name}': {e}")

	def _cache_scaled_surface(
		self,
		cache: OrderedDict,
		key: tuple,
		value: pygame.Surface,
		max_size: int
	) -> pygame.Surface:
		"""Store a scaled surface with simple LRU eviction."""
		if key in cache:
			cache.move_to_end(key)
			return cache[key]
		cache[key] = value
		if len(cache) > max_size:
			cache.popitem(last=False)
		return value
	
	def get_piece_sprite(self, piece_type: PieceType, color: Color, size: Optional[tuple[int, int]] = None) -> Optional[pygame.Surface]:
		"""Get a piece sprite, optionally scaled to size."""
		sprite = self.piece_sprites.get((piece_type, color))
		
		if sprite and size:
			width, height = size
			cache_key = (piece_type, color, width, height)
			cached = self.scaled_piece_cache.get(cache_key)
			if cached is not None:
				self.scaled_piece_cache.move_to_end(cache_key)
				return cached
			scaled = pygame.transform.smoothscale(sprite, size)
			return self._cache_scaled_surface(
				self.scaled_piece_cache,
				cache_key,
				scaled,
				self.max_scaled_pieces,
			)
		
		return sprite
	
	def get_board(self, size: Optional[tuple[int, int]] = None) -> Optional[pygame.Surface]:
		"""Get the board image, optionally scaled."""
		if self.board_image and size:
			width, height = size
			cache_key = (width, height)
			cached = self.scaled_board_cache.get(cache_key)
			if cached is not None:
				self.scaled_board_cache.move_to_end(cache_key)
				return cached
			scaled = pygame.transform.smoothscale(self.board_image, size)
			return self._cache_scaled_surface(
				self.scaled_board_cache,
				cache_key,
				scaled,
				self.max_scaled_boards,
			)
		
		return self.board_image
	
	def list_available_piece_sets(self) -> list[str]:
		"""List all available piece sets."""
		piece_dir = self.assets_dir / "piece"
		if piece_dir.exists():
			return sorted(d.name for d in piece_dir.iterdir() if d.is_dir())
		return []
	
	def list_available_boards(self) -> list[str]:
		"""List all available board images, without thumbnails, originals and square markers (`blue.orig.jpg`)."""
		board_dir = self.assets_dir / "images" / "board"
		if board_dir.exists():
			return sorted(f.name for f in board_dir.iterdir()
				if f.is_file() and f.suffix in ['.png', '.jpg', '.jpeg'] and "." not in f.stem)
		return []


# Singleton instance
_asset_loader: Optional[AssetLoader] = None


def get_asset_loader() -> AssetLoader:
	"""Get or create the asset loader singleton."""
	global _asset_loader
	if _asset_loader is None:
		_asset_loader = AssetLoader()
	return _asset_loader
