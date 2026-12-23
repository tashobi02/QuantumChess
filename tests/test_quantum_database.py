"""Tests for quantum match persistence and derived bot analytics."""

import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from backend import db_viewer
from backend.ai import MatchConfig, SimulationRunner, build_controller
from backend.ai.controllers import BOT_CATALOG, CONTROLLER_CATALOG
from backend.ai.models import AgentIdentity
from backend.database import GameDatabase
from backend.state import Color


def _make_test_db() -> tuple[TemporaryDirectory, GameDatabase]:
	temp_dir = TemporaryDirectory()
	db = GameDatabase(Path(temp_dir.name) / "quantum_chess_test.db")
	return temp_dir, db


def test_quantum_bot_match_persists_actions_and_stats() -> None:
	temp_dir, db = _make_test_db()
	try:
		runner = SimulationRunner(
			MatchConfig(
				white_controller_key="heuristic_v2",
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
		assert "Heuristic Bot v2" in bot_names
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
		white_controller_key="heuristic_v2",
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


def _run_match(white: str, black: str, **config):
	config = MatchConfig(
		white_controller_key=white, black_controller_key=black, seed=23, **config
	)
	return SimulationRunner(config).run()


def test_quantum_match_starts_its_duration_before_it_ends() -> None:
	temp_dir, db = _make_test_db()
	try:
		result = _run_match("random_v1", "random_v1", max_full_moves=1)
		result.duration_seconds = 90
		match = db.get_quantum_match_by_id(db.record_quantum_match(result))
		start = datetime.fromisoformat(match["start_time"])
		end = datetime.fromisoformat(match["end_time"])
		assert end - start == timedelta(seconds=90)
	finally:
		temp_dir.cleanup()


def test_self_play_is_counted_separately_from_the_match_record() -> None:
	temp_dir, db = _make_test_db()
	try:
		self_play = _run_match("random_v1", "random_v1", max_full_moves=3)
		db.record_quantum_match(self_play)
		aborted = SimulationRunner(
			MatchConfig(white_controller_key="random_v1", black_controller_key="random_v1", seed=5)
		).finalize_aborted()
		db.record_quantum_match(aborted)

		# Only self-play so far: a row with no matches, but with the actions of both sides.
		(random_stats,) = db.get_quantum_bot_stats("Random Bot")
		record = ("matches_played", "matches_won", "matches_lost", "matches_drawn")
		assert [random_stats[key] for key in record] == [0, 0, 0, 0]
		assert random_stats["self_play_matches"] == 1
		assert random_stats["actions_total"] == self_play.total_plies
		assert db.get_quantum_bot_leaderboard() == []

		versus = _run_match("heuristic_v2", "random_v1", max_full_moves=1)
		db.record_quantum_match(versus)

		(random_stats,) = db.get_quantum_bot_stats("Random Bot")
		assert random_stats["matches_played"] == 1
		assert random_stats["matches_won"] + random_stats["matches_lost"] + random_stats["matches_drawn"] == 1
		assert random_stats["self_play_matches"] == 1
		sides = (self_play.white_summary, self_play.black_summary, versus.black_summary)
		assert random_stats["actions_total"] == sum(side.actions_total for side in sides)
		assert random_stats["average_legal_actions"] == pytest.approx(
			sum(side.average_legal_actions for side in sides) / 3
		)
		# A self-play match is still one match in the per-match average.
		assert random_stats["average_full_moves"] == pytest.approx(
			(self_play.full_moves + versus.full_moves) / 2
		)
		leaders = {row["agent_name"]: row for row in db.get_quantum_bot_leaderboard()}
		assert leaders["Random Bot"]["self_play_matches"] == 1
		assert leaders["Heuristic Bot v2"]["self_play_matches"] == 0
	finally:
		temp_dir.cleanup()


def test_each_move_time_limit_gets_its_own_bot_entry() -> None:
	base = CONTROLLER_CATALOG["random_v1"].version
	for limit in (None, 0):
		controller = build_controller("random_v1", Color.WHITE, move_time_limit_ms=limit)
		assert controller.agent_identity.version == base
	human = build_controller("human", Color.WHITE, move_time_limit_ms=250)
	assert human.agent_identity.version == ""

	temp_dir, db = _make_test_db()
	try:
		for limit in (250, 500, 500):
			db.record_quantum_match(
				_run_match("heuristic_v2", "random_v1", max_full_moves=1, move_time_limit_ms=limit)
			)
		rows = db.get_quantum_bot_stats("Random Bot")
		assert {row["version"]: row["matches_played"] for row in rows} == {
			f"{base}/250ms": 1,
			f"{base}/500ms": 2,
		}
	finally:
		temp_dir.cleanup()


def test_bot_stats_screen_shows_self_play_apart_from_matches(monkeypatch, capsys) -> None:
	temp_dir, db = _make_test_db()
	monkeypatch.setattr(db_viewer, "get_database", lambda: db)
	try:
		db.record_quantum_match(_run_match("random_v1", "random_v1", max_full_moves=1))
		db_viewer.show_bot_stats("Random Bot")
		output = capsys.readouterr().out
		assert "Matches: 0 | Won: 0 | Lost: 0 | Drawn: 0\n  Self-play matches (not counted above): 1\n" in output

		db.record_quantum_match(_run_match("heuristic_v2", "random_v1", max_full_moves=1))
		db_viewer.show_bot_stats("Random Bot")
		output = capsys.readouterr().out
		assert "Matches: 1 | " in output
		assert "Self-play matches (not counted above): 1\n" in output
		db_viewer.show_bot_stats("Heuristic Bot v2")
		assert "Self-play matches (not counted above): 0\n" in capsys.readouterr().out
	finally:
		temp_dir.cleanup()


def test_bot_leaderboard_labels_each_time_limit_and_stays_aligned(monkeypatch, capsys) -> None:
	temp_dir, db = _make_test_db()
	monkeypatch.setattr(db_viewer, "get_database", lambda: db)
	try:
		result = _run_match("random_v1", "heuristic_v2", max_full_moves=1)
		# Every catalog bot at the longest GUI limit, plus one of them at a second limit.
		bots = list(BOT_CATALOG)
		entries = [(key, 1500) for key in bots] + [(bots[0], 500)]
		labels = []
		for key, limit in entries:
			opponent = bots[(bots.index(key) + 1) % len(bots)]
			result.white_agent = build_controller(key, Color.WHITE, move_time_limit_ms=limit).agent_identity
			result.black_agent = build_controller(opponent, Color.BLACK, move_time_limit_ms=1500).agent_identity
			db.record_quantum_match(result)
			definition = BOT_CATALOG[key]
			labels.append(f"{definition.label} ({definition.strategy_name} {definition.version}/{limit}ms)")

		db_viewer.show_bot_leaderboard(len(entries))
		lines = capsys.readouterr().out.splitlines()
		start = next(i for i, line in enumerate(lines) if line.startswith("Rank"))
		header, separator = lines[start], lines[start + 1]
		rows = [line for line in lines[start + 2:] if line]
		bot_column, wins_column = header.index("Bot"), header.index("Wins")
		matches_column = header.index("Matches")

		assert sorted(row[bot_column:wins_column].rstrip() for row in rows) == sorted(labels)
		for row in rows:
			assert row[wins_column - 1] == " " and row[wins_column].isdigit(), row
			assert row[matches_column - 1] == " " and row[matches_column].isdigit(), row
		assert set(separator) == {"-"} and len(separator) >= len(header.rstrip())
	finally:
		temp_dir.cleanup()


def test_stored_rows_of_removed_bots_are_still_listed(monkeypatch, capsys) -> None:
	temp_dir, db = _make_test_db()
	monkeypatch.setattr(db_viewer, "get_database", lambda: db)
	try:
		result = _run_match("random_v1", "random_v1", max_full_moves=1)
		removed = {"Heuristic Bot": "heuristic_v1", "MCTS Bot": "mcts_v1", "Hybrid Bot": "hybrid_v1"}
		for name, strategy in removed.items():
			result.white_agent = AgentIdentity(name=name, kind="bot", strategy_name=strategy, version="v1")
			db.record_quantum_match(result)

		db_viewer.show_bot_stats()
		listed = capsys.readouterr().out
		for name, strategy in removed.items():
			assert f"{name} ({strategy} v1)" in listed
			db_viewer.show_bot_stats(name)
			assert "Matches: 1 | " in capsys.readouterr().out
	finally:
		temp_dir.cleanup()


def test_recent_quantum_matches_join_both_agents_newest_first() -> None:
	temp_dir, db = _make_test_db()
	try:
		assert db.get_recent_quantum_matches(limit=10) == []
		versus = db.record_quantum_match(
			_run_match("heuristic_v2", "random_v1", max_full_moves=1, move_time_limit_ms=250)
		)
		aborted = db.record_quantum_match(
			SimulationRunner(
				MatchConfig(white_controller_key="human", black_controller_key="random_v1", seed=5)
			).finalize_aborted()
		)
		self_play = db.record_quantum_match(_run_match("random_v1", "random_v1", max_full_moves=1))
		# Stored order is not date order.
		with db._get_connection() as conn:
			for match_id, month in ((versus, 5), (aborted, 3), (self_play, 4)):
				conn.execute(
					"UPDATE quantum_matches SET end_time = ? WHERE id = ?",
					(f"2026-0{month}-01T10:00:00", match_id),
				)
		before = db.db_path.read_bytes()

		rows = db.get_recent_quantum_matches(limit=10)
		assert [row["id"] for row in rows] == [versus, self_play, aborted]
		newest = rows[0]
		assert (newest["white_name"], newest["white_version"]) == ("Heuristic Bot v2", "v3/250ms")
		assert (newest["black_name"], newest["black_version"]) == ("Random Bot", "v1/250ms")
		assert (newest["total_plies"], newest["end_time"]) == (2, "2026-05-01T10:00:00")
		assert rows[1]["white_agent_id"] == rows[1]["black_agent_id"]
		assert (rows[2]["result_type"], rows[2]["winner"], rows[2]["white_name"]) == ("aborted", None, "Player 1")
		assert [row["id"] for row in db.get_recent_quantum_matches(limit=2)] == [versus, self_play]
		assert db.db_path.read_bytes() == before
	finally:
		temp_dir.cleanup()


def test_recent_quantum_matches_keep_a_match_whose_agent_row_is_gone() -> None:
	temp_dir, db = _make_test_db()
	try:
		match_id = db.record_quantum_match(_run_match("heuristic_v2", "random_v1", max_full_moves=1))
		conn = sqlite3.connect(db.db_path)  # foreign keys are off on a plain connection
		conn.execute("DELETE FROM agents WHERE name = 'Random Bot'")
		conn.commit()
		conn.close()

		(row,) = db.get_recent_quantum_matches(limit=10)
		assert (row["id"], row["white_name"], row["black_name"]) == (match_id, "Heuristic Bot v2", None)
	finally:
		temp_dir.cleanup()


def test_quantum_match_actions_come_back_by_ply_with_unreadable_snapshots_as_none() -> None:
	temp_dir, db = _make_test_db()
	try:
		result = _run_match("heuristic_v2", "random_v1", max_full_moves=2)
		match_id = db.record_quantum_match(result)
		with db._get_connection() as conn:
			conn.execute(
				"""UPDATE quantum_match_actions SET board_state_json = '{"turn": ' WHERE match_id = ? AND ply_number = 2""",
				(match_id,),
			)
		before = db.db_path.read_bytes()

		actions = db.get_quantum_match_actions(match_id)
		assert [action["ply_number"] for action in actions] == [1, 2, 3, 4]
		stored = [json.loads(json.dumps(record.board_state)) for record in result.action_records]
		stored[1] = None
		assert [action["board_state_json"] for action in actions] == stored
		assert db.db_path.read_bytes() == before
	finally:
		temp_dir.cleanup()


def test_recent_quantum_matches_can_be_narrowed_to_one_match() -> None:
	temp_dir, db = _make_test_db()
	try:
		first = db.record_quantum_match(_run_match("random_v1", "random_v1", max_full_moves=1))
		second = db.record_quantum_match(_run_match("heuristic_v2", "random_v1", max_full_moves=1))
		before = db.db_path.read_bytes()

		(row,) = db.get_recent_quantum_matches(limit=1, match_id=first)
		assert (row["id"], row["white_name"], row["total_plies"]) == (first, "Random Bot", 2)
		assert db.get_recent_quantum_matches(limit=1, match_id=second + 1) == []
		assert db.db_path.read_bytes() == before
	finally:
		temp_dir.cleanup()


def test_quantum_match_actions_read_a_damaged_list_as_none() -> None:
	temp_dir, db = _make_test_db()
	try:
		match_id = db.record_quantum_match(_run_match("heuristic_v2", "random_v1", max_full_moves=2))
		damaged = {1: "source_squares", 2: "target_squares", 3: "events_json"}
		with db._get_connection() as conn:
			for ply, column in damaged.items():
				conn.execute(f"UPDATE quantum_match_actions SET {column} = '[' WHERE ply_number = ?", (ply,))
		before = db.db_path.read_bytes()

		actions = db.get_quantum_match_actions(match_id)
		assert len(actions) == 4
		for action in actions:
			for column in damaged.values():
				assert (action[column] is None) == (damaged.get(action["ply_number"]) == column)
		assert db.db_path.read_bytes() == before
	finally:
		temp_dir.cleanup()


def run_all_tests():
	"""Run the quantum database tests."""
	test_quantum_bot_match_persists_actions_and_stats()
	test_human_vs_bot_aborted_match_is_persisted()
	test_opening_and_reading_does_not_change_the_file()
	test_read_only_database_opens_and_reads()
	test_rebuild_stats_restores_derived_tables()
	test_quantum_match_starts_its_duration_before_it_ends()
	test_self_play_is_counted_separately_from_the_match_record()
	test_each_move_time_limit_gets_its_own_bot_entry()
	test_recent_quantum_matches_join_both_agents_newest_first()
	test_recent_quantum_matches_keep_a_match_whose_agent_row_is_gone()
	test_quantum_match_actions_come_back_by_ply_with_unreadable_snapshots_as_none()
	test_recent_quantum_matches_can_be_narrowed_to_one_match()
	test_quantum_match_actions_read_a_damaged_list_as_none()
	return True


if __name__ == "__main__":
	run_all_tests()
