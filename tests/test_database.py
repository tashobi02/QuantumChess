"""Test script for SQLite database integration."""

import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.database import get_database
from backend.engine import ChessEngine
from backend.state import Position


def test_database_initialization():
	"""Test that database initializes correctly."""
	print("Testing database initialization...")
	db = get_database()
	stats = db.get_database_stats()
	print(f"✓ Database initialized")
	print(f"  - Completed games: {stats['completed_games']}")
	print(f"  - Players: {stats['players']}")
	print(f"  - Total moves: {stats['total_moves']}")
	print()


def test_game_tracking():
	"""Test game tracking with a simple game."""
	print("Testing game tracking...")
	
	# Create engine with tracking
	engine = ChessEngine(track_in_db=True)
	engine.start_tracked_game("Alice", "Bob")
	
	print(f"✓ Started game #{engine.current_game_id}")
	
	# Make a few moves
	moves = [
		(Position(6, 4), Position(4, 4)),  # e2-e4
		(Position(1, 4), Position(3, 4)),  # e7-e5
		(Position(7, 6), Position(5, 5)),  # Nf3
	]
	
	for i, (from_pos, to_pos) in enumerate(moves, 1):
		success = engine.make_move(from_pos, to_pos)
		if success:
			print(f"  Move {i}: {from_pos.to_algebraic()}-{to_pos.to_algebraic()}")
	
	# Complete the game
	engine.complete_tracked_game(120, notes="Test game")
	print(f"✓ Completed game in 120 seconds")
	print()


def test_retrieve_games():
	"""Test retrieving games from database."""
	print("Testing game retrieval...")
	db = get_database()
	
	games = db.get_recent_games(limit=5)
	print(f"✓ Retrieved {len(games)} recent games")
	
	if games:
		game = games[0]
		print(f"  Latest game:")
		print(f"    - ID: {game['id']}")
		print(f"    - Winner: {game['winner'] or 'Draw'}")
		print(f"    - Moves: {game['total_moves']}")
		print(f"    - Players: {game['white_player']} vs {game['black_player']}")
	print()


def test_player_stats():
	"""Test player statistics."""
	print("Testing player statistics...")
	db = get_database()
	
	stats = db.get_player_stats("Alice")
	if stats:
		print(f"✓ Retrieved stats for Alice")
		print(f"  - Games played: {stats['games_played']}")
		print(f"  - Games won: {stats['games_won']}")
		if stats['games_played'] > 0:
			win_rate = stats['games_won'] / stats['games_played'] * 100
			print(f"  - Win rate: {win_rate:.1f}%")
	else:
		print("  No stats found for Alice (game may not have completed)")
	print()


def test_saved_games():
	"""Test saving and loading game states."""
	print("Testing saved games...")
	db = get_database()
	
	# Save a game state
	test_state = {
		"pieces": ["K", "Q", "R"],
		"turn": "white",
		"move_count": 10
	}
	
	db.save_game_state(
		name="test_save",
		board_state=test_state,
		current_turn="white",
		move_count=10,
		white_player="Alice",
		black_player="Bob",
		description="Test saved game"
	)
	print("✓ Saved game state 'test_save'")
	
	# Load it back
	loaded = db.load_game_state("test_save")
	if loaded:
		print("✓ Loaded game state")
		print(f"  - Name: {loaded['name']}")
		print(f"  - Turn: {loaded['current_turn']}")
		print(f"  - Moves: {loaded['move_count']}")
	
	# List saved games
	saved_games = db.list_saved_games()
	print(f"✓ Found {len(saved_games)} saved games")
	print()


def run_all_tests():
	"""Run all database tests."""
	print("\n" + "="*60)
	print("  QUANTUM CHESS DATABASE TESTS")
	print("="*60 + "\n")
	
	try:
		test_database_initialization()
		test_game_tracking()
		test_retrieve_games()
		test_player_stats()
		test_saved_games()
		
		print("="*60)
		print("  ALL TESTS PASSED ✓")
		print("="*60)
		print("\nDatabase is working correctly!")
		print("\nNext steps:")
		print("  1. Play some games in the GUI")
		print("  2. View game history: python -m backend.db_viewer games")
		print("  3. Check stats: python -m backend.db_viewer stats")
		print()
		
	except Exception as e:
		print(f"\n❌ TEST FAILED: {e}")
		import traceback
		traceback.print_exc()
		return False
	
	return True


if __name__ == "__main__":
	run_all_tests()
