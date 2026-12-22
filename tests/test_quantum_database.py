"""Tests for quantum match persistence and derived bot analytics."""

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai import MatchConfig, SimulationRunner
from backend.database import GameDatabase


def _make_test_db() -> tuple[TemporaryDirectory, GameDatabase]:
	temp_dir = TemporaryDirectory()
	db = GameDatabase(Path(temp_dir.name) / "quantum_chess_test.db")
	return temp_dir, db


def test_quantum_bot_match_persists_actions_and_stats() -> None:
	temp_dir, db = _make_test_db()
	try:
		runner = SimulationRunner(
			MatchConfig(
				white_controller_key="heuristic_v1",
				black_controller_key="random_v1",
				seed=23,
				max_full_moves=2,
			)
		)
		result = runner.run()
		match_id = db.record_quantum_match(result)

		stored_match = db.get_quantum_match_by_id(match_id)
		assert stored_match is not None
		assert stored_match["mode"] == "bot_vs_bot"
		assert stored_match["result_type"] == result.result_type

		actions = db.get_quantum_match_actions(match_id)
		assert len(actions) == result.total_plies
		assert actions[0]["notation"] == result.action_records[0].notation

		bot_names = {row["agent_name"] for row in db.get_quantum_bot_stats()}
		assert "Heuristic Bot" in bot_names
		assert "Random Bot" in bot_names
	finally:
		temp_dir.cleanup()


def test_human_vs_bot_aborted_match_is_persisted() -> None:
	temp_dir, db = _make_test_db()
	try:
		runner = SimulationRunner(
			MatchConfig(
				white_controller_key="human",
				black_controller_key="random_v1",
				seed=31,
				max_full_moves=4,
			)
		)
		human_action = runner.available_actions()[0]
		runner.apply_action(human_action)
		runner.step()
		result = runner.finalize_aborted()
		match_id = db.record_quantum_match(result)

		stored_match = db.get_quantum_match_by_id(match_id)
		assert stored_match is not None
		assert stored_match["mode"] == "human_vs_bot"
		assert stored_match["result_type"] == "aborted"

		with db._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("SELECT COUNT(*) AS count FROM agents WHERE kind = 'human'")
			human_agents = cursor.fetchone()["count"]
			cursor.execute("SELECT COUNT(*) AS count FROM agents WHERE kind = 'bot'")
			bot_agents = cursor.fetchone()["count"]

		assert human_agents == 1
		assert bot_agents == 1
	finally:
		temp_dir.cleanup()


def _fill_database(db: GameDatabase) -> int:
	"""Store one classical game and one quantum match, so every stats table has rows."""
	game_id = db.start_game("Alice", "Bob")
	db.complete_game(game_id, "white", "checkmate", total_moves=40, duration_seconds=240)
	config = MatchConfig(
		white_controller_key="heuristic_v1",
		black_controller_key="random_v1",
		seed=23,
		max_full_moves=2,
	)
	return db.record_quantum_match(SimulationRunner(config).run())


def _read_everything(db_path: Path, match_id: int) -> None:
	"""Open the database and run read-only queries."""
	db = GameDatabase(db_path)
	assert db.get_database_stats()["quantum_matches"] == 1
	assert len(db.get_recent_games()) == 1
	assert len(db.get_leaderboard()) == 2
	assert len(db.get_quantum_bot_stats()) == 2
	assert db.get_quantum_match_by_id(match_id) is not None
	assert db.get_quantum_match_actions(match_id)


def test_opening_and_reading_does_not_change_the_file() -> None:
	temp_dir, db = _make_test_db()
	try:
		match_id = _fill_database(db)
		before = db.db_path.read_bytes()
		_read_everything(db.db_path, match_id)
		assert db.db_path.read_bytes() == before
	finally:
		temp_dir.cleanup()


def test_read_only_database_opens_and_reads() -> None:
	temp_dir, db = _make_test_db()
	try:
		match_id = _fill_database(db)
		db.db_path.chmod(0o444)
		_read_everything(db.db_path, match_id)
	finally:
		temp_dir.cleanup()


def test_rebuild_stats_restores_derived_tables() -> None:
	temp_dir, db = _make_test_db()
	try:
		_fill_database(db)
		with db._get_connection() as conn:
			conn.execute("DELETE FROM player_stats")
			conn.execute("DELETE FROM quantum_agent_stats")
		db.rebuild_stats()
		assert len(db.get_all_players_stats()) == 2
		assert len(db.get_quantum_bot_stats()) == 2
	finally:
		temp_dir.cleanup()


def run_all_tests():
	"""Run the quantum database tests."""
	test_quantum_bot_match_persists_actions_and_stats()
	test_human_vs_bot_aborted_match_is_persisted()
	test_opening_and_reading_does_not_change_the_file()
	test_read_only_database_opens_and_reads()
	test_rebuild_stats_restores_derived_tables()
	return True


if __name__ == "__main__":
	run_all_tests()
