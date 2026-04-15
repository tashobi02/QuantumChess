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


def run_all_tests():
	"""Run the quantum database tests."""
	test_quantum_bot_match_persists_actions_and_stats()
	test_human_vs_bot_aborted_match_is_persisted()
	return True


if __name__ == "__main__":
	run_all_tests()
