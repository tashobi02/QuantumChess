"""Exit codes and output of the command-line entry points."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import main
from backend import database, db_viewer

ROOT = Path(__file__).parent.parent


def _exit_code(entry, monkeypatch, *args) -> int:
	monkeypatch.setattr(sys, "argv", ["prog", *args])
	try:
		entry()
	except SystemExit as exc:
		return exc.code
	return 0


@pytest.fixture
def gui_launches(monkeypatch):
	launches = []
	fake = SimpleNamespace(run_pygame_gui=lambda: launches.append(True))
	monkeypatch.setitem(sys.modules, "frontend.pygame_gui", fake)
	return launches


@pytest.mark.parametrize("args", [(), ("--gui",)])
def test_main_opens_gui(monkeypatch, gui_launches, args):
	assert _exit_code(main.main, monkeypatch, *args) == 0
	assert gui_launches == [True]


@pytest.mark.parametrize("flag", ["--info", "--help", "-h"])
def test_main_prints_info(monkeypatch, capsys, gui_launches, flag):
	assert _exit_code(main.main, monkeypatch, flag) == 0
	assert "Quantum Chess Project Overview" in capsys.readouterr().out
	assert gui_launches == []


@pytest.mark.parametrize("args", [("--foo",), ("simulate",), ("--gui", "extra"), ("--info", "--foo")])
def test_main_rejects_unknown_arguments(monkeypatch, capsys, gui_launches, args):
	assert _exit_code(main.main, monkeypatch, *args) == 2
	assert "Usage:" in capsys.readouterr().err
	assert gui_launches == []


def test_main_unknown_option_exits_2_without_importing_pygame(tmp_path):
	(tmp_path / "pygame.py").write_text("raise ImportError('pygame must not be imported')\n")
	env = dict(os.environ, PYTHONPATH=str(tmp_path), PYTHONDONTWRITEBYTECODE="1")
	result = subprocess.run(
		[sys.executable, "main.py", "--foo"],
		cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
	)
	assert result.returncode == 2
	assert "Usage:" in result.stderr


@pytest.mark.parametrize(
	"args",
	[
		(), ("--help",), ("-h",), ("games",), ("games", "3"), ("stats",), ("leaderboard",),
		("saved",), ("dbstats",), ("botstats",), ("botleaderboard",), ("botleaderboard", "3"),
	],
)
def test_viewer_commands_succeed_on_empty_database(monkeypatch, capsys, args):
	assert _exit_code(db_viewer.main, monkeypatch, *args) == 0
	captured = capsys.readouterr()
	assert captured.out
	assert captured.err == ""


@pytest.mark.parametrize(
	"args",
	[
		("bogus",), ("game",), ("game", "abc"), ("game", "999"), ("games", "abc"),
		("leaderboard", "abc"), ("botleaderboard", "abc"), ("stats", "Nobody"), ("botstats", "Nobody"),
	],
)
def test_viewer_errors_exit_1_with_message_on_stderr(monkeypatch, capsys, args):
	assert _exit_code(db_viewer.main, monkeypatch, *args) == 1
	captured = capsys.readouterr()
	assert captured.err
	assert captured.out == ""


@pytest.mark.parametrize(
	"args",
	[
		("saved", "x"), ("dbstats", "x"), ("rebuild-stats", "--help"), ("rebuild-stats", "bogus"),
		("games", "1", "x"), ("game", "1", "x"), ("stats", "Ann", "x"), ("leaderboard", "1", "x"),
		("botstats", "Ann", "x"), ("botleaderboard", "1", "x"),
		("games", "0"), ("games", "-1"), ("leaderboard", "0"), ("leaderboard", "-1"),
		("botleaderboard", "0"), ("botleaderboard", "-1"),
	],
)
def test_viewer_rejects_bad_arguments_before_touching_the_database(monkeypatch, capsys, args):
	db = database.get_database()
	calls = []

	def recording_get_database():
		calls.append("get_database")
		return db

	monkeypatch.setattr(db, "rebuild_stats", lambda: calls.append("rebuild_stats"))
	monkeypatch.setattr(db_viewer, "get_database", recording_get_database)

	assert _exit_code(db_viewer.main, monkeypatch, *args) == 1
	captured = capsys.readouterr()
	assert captured.err
	assert captured.out == ""
	assert calls == []


def test_viewer_database_error_exits_1(monkeypatch, capsys):
	def broken():
		raise RuntimeError("database is locked")

	monkeypatch.setattr(db_viewer, "get_database", broken)
	assert _exit_code(db_viewer.main, monkeypatch, "dbstats") == 1
	assert "database is locked" in capsys.readouterr().err


def test_viewer_rebuild_stats_recomputes_statistics(monkeypatch, capsys):
	db = database.get_database()
	db.complete_game(db.start_game("Ann", "Bob"), "white", "checkmate", 10, 30)
	with db._get_connection() as conn:
		conn.execute("DELETE FROM player_stats")

	assert _exit_code(db_viewer.main, monkeypatch, "rebuild-stats") == 0
	assert len(capsys.readouterr().out.splitlines()) == 1
	assert db.get_player_stats("Ann")["games_won"] == 1
	assert _exit_code(db_viewer.main, monkeypatch, "stats", "Ann") == 0


def test_viewer_draw_is_not_reported_as_a_win(monkeypatch, capsys):
	db = database.get_database()
	game_id = db.start_game("Ann", "Bob")
	db.complete_game(game_id, None, "stalemate", 10, 30)

	assert _exit_code(db_viewer.main, monkeypatch, "game", str(game_id)) == 0
	assert "Result: Draw by stalemate" in capsys.readouterr().out


@pytest.mark.parametrize(
	"args, header",
	[(("botstats",), "QUANTUM BOT STATISTICS"), (("botleaderboard", "3"), "TOP 3 QUANTUM BOTS")],
)
def test_viewer_has_bot_commands(monkeypatch, capsys, args, header):
	assert _exit_code(db_viewer.main, monkeypatch, *args) == 0
	assert header in capsys.readouterr().out
