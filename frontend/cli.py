"""Command-line interface for non-GUI project actions."""

import argparse
from typing import Optional

from backend import db_viewer


def _build_parser() -> argparse.ArgumentParser:
	parser = argparse.ArgumentParser(
		prog="python main.py --cli",
		description="Quantum Chess CLI utilities",
	)
	subparsers = parser.add_subparsers(dest="command")

	games_parser = subparsers.add_parser("games", help="Show recent completed games")
	games_parser.add_argument("limit", nargs="?", type=int, default=10, help="Number of games to show")

	game_parser = subparsers.add_parser("game", help="Show details for one game")
	game_parser.add_argument("id", type=int, help="Game ID")

	stats_parser = subparsers.add_parser("stats", help="Show player statistics")
	stats_parser.add_argument("player", nargs="?", default=None, help="Player name (optional)")

	leaderboard_parser = subparsers.add_parser("leaderboard", help="Show top players")
	leaderboard_parser.add_argument("limit", nargs="?", type=int, default=10, help="Number of players to show")

	subparsers.add_parser("saved", help="Show saved games")
	subparsers.add_parser("dbstats", help="Show database summary")

	return parser


def run_cli(argv: Optional[list[str]] = None) -> None:
	"""Run the CLI command handler.

	Args:
		argv: Optional CLI arguments (excluding `--cli`).
	"""
	parser = _build_parser()
	args = parser.parse_args(argv)

	if args.command == "games":
		db_viewer.show_recent_games(args.limit)
	elif args.command == "game":
		db_viewer.show_game_details(args.id)
	elif args.command == "stats":
		db_viewer.show_player_stats(args.player)
	elif args.command == "leaderboard":
		db_viewer.show_leaderboard(args.limit)
	elif args.command == "saved":
		db_viewer.show_saved_games()
	elif args.command == "dbstats":
		db_viewer.show_database_stats()
	else:
		parser.print_help()
