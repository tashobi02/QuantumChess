"""Test script to verify Lichess assets are loading correctly."""

import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

import pygame
from frontend.assets import get_asset_loader
from backend.state import PieceType, Color


def test_assets():
	"""Test asset loading."""
	pygame.init()
	
	print("=" * 60)
	print("Testing Lichess Asset Loading")
	print("=" * 60)
	
	# Get asset loader
	assets = get_asset_loader()
	
	# List available assets
	print("\n1. Available Piece Sets:")
	piece_sets = assets.list_available_piece_sets()
	for i, piece_set in enumerate(piece_sets[:10], 1):  # Show first 10
		print(f"   {i}. {piece_set}")
	if len(piece_sets) > 10:
		print(f"   ... and {len(piece_sets) - 10} more")
	
	print("\n2. Available Boards:")
	boards = assets.list_available_boards()
	for i, board in enumerate(boards[:10], 1):  # Show first 10
		print(f"   {i}. {board}")
	if len(boards) > 10:
		print(f"   ... and {len(boards) - 10} more")
	
	# Load board
	print("\n3. Loading Board:")
	print(f"   Attempting to load: blue.png")
	board = assets.load_board("blue.png")
	if board:
		print(f"   ✓ Board loaded successfully: {board.get_size()}")
	else:
		print(f"   ✗ Board failed to load")
	
	# Load pieces
	print("\n4. Loading Pieces:")
	print(f"   Attempting to load piece set: cburnett")
	assets.load_pieces("cburnett")
	
	piece_count = len(assets.piece_sprites)
	print(f"   ✓ Loaded {piece_count}/12 piece sprites")
	
	# Test individual pieces
	print("\n5. Testing Individual Pieces:")
	test_pieces = [
		(PieceType.KING, Color.WHITE),
		(PieceType.QUEEN, Color.BLACK),
		(PieceType.PAWN, Color.WHITE),
	]
	
	for piece_type, color in test_pieces:
		sprite = assets.get_piece_sprite(piece_type, color)
		if sprite:
			print(f"   ✓ {color.value.capitalize()} {piece_type.value}: {sprite.get_size()}")
		else:
			print(f"   ✗ {color.value.capitalize()} {piece_type.value}: Failed")
	
	# Load sounds
	print("\n6. Loading Sounds:")
	assets.load_sounds()
	sound_count = len([s for s in assets.sounds.values() if s])
	print(f"   Loaded {sound_count}/{len(assets.sounds)} sounds")
	
	for sound_name, sound in assets.sounds.items():
		status = "✓" if sound else "✗"
		print(f"   {status} {sound_name}")
	
	print("\n" + "=" * 60)
	print("Asset Loading Test Complete!")
	print("=" * 60)
	
	pygame.quit()


if __name__ == "__main__":
	test_assets()
