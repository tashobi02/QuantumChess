"""Assertion-based tests for SQLite database integration."""

import sqlite3
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import MatchConfig, SimulationRunner
from backend.database import GameDatabase
from backend.engine import ChessEngine
from backend.state import Position


def _make_test_db() -> tuple[TemporaryDirectory, GameDatabase]:
	"""Create an isolated temporary database for one test."""
	temp_dir = TemporaryDirectory()
	db = GameDatabase(Path(temp_dir.name) / "quantum_chess_test.db")
	return temp_dir, db


def _make_tracked_engine(db: GameDatabase) -> ChessEngine:
	"""Create a tracked engine wired to the provided database."""
	return ChessEngine(track_in_db=True, db=db)


def _play_fools_mate(engine: ChessEngine) -> None:
	"""Play a deterministic checkmate sequence."""
	moves = [
		("f2", "f3"),
		("e7", "e5"),
		("g2", "g4"),
		("d8", "h4"),
	]

	for from_sq, to_sq in moves:
		success = engine.make_move(Position.from_algebraic(from_sq), Position.from_algebraic(to_sq))
		assert success, f"Failed to play move {from_sq}->{to_sq}"


def test_database_initialization() -> None:
	"""Database starts empty and schema is initialized."""
	temp_dir, db = _make_test_db()
	try:
		stats = db.get_database_stats()
		assert stats["completed_games"] == 0
		assert stats["saved_games"] == 0
		assert stats["players"] == 0
		assert stats["total_moves"] == 0
	finally:
		temp_dir.cleanup()


def test_engine_with_injected_db_never_opens_the_shared_database() -> None:
	"""A caller that passes db= must not touch the process-wide database."""
	temp_dir, db = _make_test_db()
	try:
		with patch("backend.database.get_database", side_effect=AssertionError("shared database opened")):
			engine = ChessEngine(track_in_db=True, db=db)
		assert engine.db is db
	finally:
		temp_dir.cleanup()


def test_game_tracking_and_move_flags() -> None:
	"""Tracked game stores decisive result and per-move check/checkmate flags."""
	temp_dir, db = _make_test_db()
	try:
		engine = _make_tracked_engine(db)
		engine.start_tracked_game("Alice", "Bob")

		_play_fools_mate(engine)
		assert engine.board.is_checkmate, "Expected Fool's Mate to end in checkmate"

		engine.complete_tracked_game(120, notes="Test checkmate game")

		game = db.get_game_by_id(engine.current_game_id)
		assert game is not None
		assert game["winner"] == "black"
		assert game["result_type"] == "checkmate"
		assert game["total_moves"] == 4

		moves = db.get_game_moves(engine.current_game_id)
		assert len(moves) == 4
		last_move = moves[-1]
		assert last_move["notation"] == "Qd8-h4"
		assert int(last_move["is_check"]) == 1
		assert int(last_move["is_checkmate"]) == 1
	finally:
		temp_dir.cleanup()


def test_completed_vs_incomplete_games_and_stats() -> None:
	"""Only completed games count as completed; draws are included; incomplete games are excluded."""
	temp_dir, db = _make_test_db()
	try:
		# Completed draw
		draw_game_id = db.start_game("Carol", "Dave")
		db.complete_game(draw_game_id, None, "stalemate", total_moves=60, duration_seconds=300)

		# Completed decisive game
		win_game_id = db.start_game("Alice", "Bob")
		db.complete_game(win_game_id, "white", "checkmate", total_moves=40, duration_seconds=240)

		# Incomplete/aborted game
		incomplete_game_id = db.start_game("Eve", "Frank")
		db.complete_game(incomplete_game_id, None, "incomplete", total_moves=3, duration_seconds=45)

		recent_games = db.get_recent_games(limit=10)
		recent_ids = {game["id"] for game in recent_games}
		assert draw_game_id in recent_ids
		assert win_game_id in recent_ids
		assert incomplete_game_id not in recent_ids

		stats = db.get_database_stats()
		assert stats["completed_games"] == 2

		carol_stats = db.get_player_stats("Carol")
		assert carol_stats is not None
		assert carol_stats["games_drawn"] == 1

		alice_stats = db.get_player_stats("Alice")
		assert alice_stats is not None
		assert alice_stats["games_won"] == 1

		assert db.get_player_stats("Eve") is None
		assert db.get_player_stats("Frank") is None
	finally:
		temp_dir.cleanup()


def test_saved_games_round_trip() -> None:
	"""Saved game data can be persisted and loaded without mutating structure."""
	temp_dir, db = _make_test_db()
	try:
		test_state = {
			"pieces": ["K", "Q", "R"],
			"turn": "white",
			"move_count": 10,
		}

		db.save_game_state(
			name="test_save",
			board_state=test_state,
			current_turn="white",
			move_count=10,
			white_player="Alice",
			black_player="Bob",
			description="Test saved game",
		)

		loaded = db.load_game_state("test_save")
		assert loaded is not None
		assert loaded["name"] == "test_save"
		assert loaded["current_turn"] == "white"
		assert loaded["move_count"] == 10
		assert loaded["board_state"] == test_state

		all_saves = db.list_saved_games()
		assert len(all_saves) == 1
		assert all_saves[0]["name"] == "test_save"
	finally:
		temp_dir.cleanup()


def _fail_inserts_into(db: GameDatabase, table: str, when: str = "1") -> None:
	"""Make SQLite raise on matching inserts, to interrupt a write half way."""
	with db._get_connection() as conn:
		conn.execute(
			f"CREATE TRIGGER fail_{table} BEFORE INSERT ON {table} WHEN {when} "
			"BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
		)


def _snapshot(db: GameDatabase, *tables: str) -> dict:
	"""Return every row of the given tables."""
	with db._get_connection() as conn:
		return {
			table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
			for table in tables
		}


def _quantum_result(seed: int):
	config = MatchConfig(
		white_controller_key="heuristic_v1",
		black_controller_key="random_v1",
		seed=seed,
		max_full_moves=2,
	)
	return SimulationRunner(config).run()


@pytest.mark.parametrize("failing_table", ["player_stats", "quantum_agent_stats"])
def test_interrupted_rebuild_keeps_old_stats_and_matches(failing_table: str) -> None:
	"""A failure between delete and insert rolls the whole rebuild back."""
	temp_dir, db = _make_test_db()
	try:
		db.complete_game(db.start_game("Alice", "Bob"), "white", "checkmate", 40, 240)
		db.record_quantum_match(_quantum_result(23))
		tables = ("games", "player_stats", "quantum_matches", "quantum_agent_stats")
		before = _snapshot(db, *tables)

		_fail_inserts_into(db, failing_table)
		with pytest.raises(sqlite3.IntegrityError, match="forced failure"):
			db.rebuild_stats()

		assert _snapshot(db, *tables) == before
	finally:
		temp_dir.cleanup()


def test_interrupted_quantum_match_is_not_half_recorded() -> None:
	"""The match, its actions and the derived stats commit together or not at all."""
	temp_dir, db = _make_test_db()
	try:
		db.record_quantum_match(_quantum_result(23))
		tables = (
			"agents",
			"quantum_matches",
			"quantum_match_actions",
			"quantum_agent_match_stats",
			"quantum_agent_stats",
		)
		before = _snapshot(db, *tables)

		_fail_inserts_into(db, "quantum_agent_stats")
		with pytest.raises(sqlite3.IntegrityError, match="forced failure"):
			db.record_quantum_match(_quantum_result(31))

		assert _snapshot(db, *tables) == before
	finally:
		temp_dir.cleanup()


def test_interrupted_game_completion_is_not_half_recorded() -> None:
	"""The game result and both players' stats commit together or not at all."""
	temp_dir, db = _make_test_db()
	try:
		game_id = db.start_game("Alice", "Bob")
		before = _snapshot(db, "games", "player_stats")

		_fail_inserts_into(db, "player_stats", when="NEW.player_name = 'Bob'")
		with pytest.raises(sqlite3.IntegrityError, match="forced failure"):
			db.complete_game(game_id, "white", "checkmate", 40, 240)

		assert _snapshot(db, "games", "player_stats") == before
	finally:
		temp_dir.cleanup()


def test_rebuild_matches_per_game_updates_and_dates_last_played() -> None:
	"""The rebuild query gives the per-game totals, with last_played taken from the games."""
	temp_dir, db = _make_test_db()
	try:
		games = [
			("Alice", "Bob", "white", "checkmate", 40, 240),
			("Bob", "Alice", "white", "checkmate", 12, 61),
			("Carol", "Alice", None, "stalemate", 60, 300),
			("Dave", "Dave", "black", "checkmate", 20, 100),
			("Alice", "Eve", None, "incomplete", 3, 45),
		]
		for day, (white, black, winner, result_type, moves, duration) in enumerate(games, start=1):
			game_id = db.start_game(white, black)
			db.complete_game(game_id, winner, result_type, moves, duration)
			with db._get_connection() as conn:
				conn.execute("UPDATE games SET end_time = ? WHERE id = ?", (f"2020-01-0{day}", game_id))

		def totals() -> dict:
			volatile = ("id", "player_name", "last_played", "updated_at")
			return {
				row["player_name"]: {key: value for key, value in row.items() if key not in volatile}
				for row in db.get_all_players_stats()
			}

		incremental = totals()
		db.rebuild_stats()
		rebuilt = totals()

		assert set(rebuilt) == {"Alice", "Bob", "Carol", "Dave"}
		for player, expected in incremental.items():
			assert rebuilt[player] == pytest.approx(expected), player
		last_played = {row["player_name"]: row["last_played"] for row in db.get_all_players_stats()}
		assert last_played == {
			"Alice": "2020-01-03",
			"Bob": "2020-01-02",
			"Carol": "2020-01-03",
			"Dave": "2020-01-04",
		}
	finally:
		temp_dir.cleanup()


def run_all_tests():
	"""Run all database tests."""
	print("\n" + "=" * 60)
	print("  QUANTUM CHESS DATABASE TESTS")
	print("=" * 60 + "\n")

	try:
		print("Testing database initialization...")
		test_database_initialization()
		print("  PASS")

		print("Testing injected database isolation...")
		test_engine_with_injected_db_never_opens_the_shared_database()
		print("  PASS")

		print("Testing game tracking and move flags...")
		test_game_tracking_and_move_flags()
		print("  PASS")

		print("Testing completed/incomplete game filtering and stats...")
		test_completed_vs_incomplete_games_and_stats()
		print("  PASS")

		print("Testing saved-game round trip...")
		test_saved_games_round_trip()
		print("  PASS")

		print("Testing all-or-nothing writes...")
		test_interrupted_rebuild_keeps_old_stats_and_matches("player_stats")
		test_interrupted_rebuild_keeps_old_stats_and_matches("quantum_agent_stats")
		test_interrupted_quantum_match_is_not_half_recorded()
		test_interrupted_game_completion_is_not_half_recorded()
		print("  PASS")

		print("Testing stats rebuild query...")
		test_rebuild_matches_per_game_updates_and_dates_last_played()
		print("  PASS")

		print("\n" + "=" * 60)
		print("  ALL DATABASE TESTS PASSED")
		print("=" * 60)
	except Exception as exc:
		print(f"\nFAIL: {exc}")
		import traceback
		traceback.print_exc()
		return False

	return True


if __name__ == "__main__":
	run_all_tests()
