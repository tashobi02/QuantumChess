"""Command-line interface for non-GUI project actions."""

import argparse
import random
from typing import Optional

from backend.ai import MatchConfig, SimulationRunner, automated_controller_keys
from backend.ai.simulation import SEED_MAX, SEED_MIN, SEED_RANGE_MESSAGE
from backend.database import get_database
from backend import db_viewer


def _seed_int(text: str) -> int:
	seed = int(text)
	if not SEED_MIN <= seed <= SEED_MAX:
		raise argparse.ArgumentTypeError(SEED_RANGE_MESSAGE)
	return seed


_seed_int.__name__ = "int"  # argparse quotes this name for non-numeric input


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

	botmatch_parser = subparsers.add_parser("botmatch", help="Run and store one quantum bot-vs-bot match")
	botmatch_parser.add_argument("--white", choices=automated_controller_keys(), default="heuristic_v2", help="White bot")
	botmatch_parser.add_argument("--black", choices=automated_controller_keys(), default="heuristic_v2", help="Black bot")
	botmatch_parser.add_argument("--seed", type=_seed_int, default=None, help="Optional deterministic seed")
	botmatch_parser.add_argument("--max-full-moves", type=int, default=200, help="Maximum completed full moves")
	botmatch_parser.add_argument(
		"--move-time-limit-ms",
		type=int,
		default=250,
		help="Maximum think time per move in milliseconds (generation + decision)",
	)

	simulate_parser = subparsers.add_parser("simulate", help="Run and store one or more quantum bot-vs-bot matches")
	simulate_parser.add_argument("--white", choices=automated_controller_keys(), default="heuristic_v2", help="White bot")
	simulate_parser.add_argument("--black", choices=automated_controller_keys(), default="heuristic_v2", help="Black bot")
	simulate_parser.add_argument("--games", type=int, default=1, help="Number of matches to run")
	simulate_parser.add_argument("--seed", type=_seed_int, default=None, help="Optional deterministic batch seed")
	simulate_parser.add_argument("--max-full-moves", type=int, default=200, help="Maximum completed full moves")
	simulate_parser.add_argument(
		"--move-time-limit-ms",
		type=int,
		default=250,
		help="Maximum think time per move in milliseconds (generation + decision)",
	)

	botstats_parser = subparsers.add_parser("botstats", help="Show stored quantum bot statistics")
	botstats_parser.add_argument("bot", nargs="?", default=None, help="Specific bot name (optional)")

	botleaderboard_parser = subparsers.add_parser("botleaderboard", help="Show the top stored quantum bots")
	botleaderboard_parser.add_argument("limit", nargs="?", type=int, default=10, help="Number of bots to show")

	subparsers.add_parser("saved", help="Show saved games")
	subparsers.add_parser("dbstats", help="Show database summary")

	return parser


def _print_single_match_report(result) -> None:
	"""Print one quantum match summary with side metrics."""
	winner = result.winner.value.capitalize() if result.winner else "Draw"
	print("\n" + "=" * 70)
	print("  QUANTUM BOT MATCH")
	print("=" * 70)
	print(f"Seed: {result.seed}")
	print(f"Mode: {result.mode}")
	print(f"Result: {winner} | {result.result_type}")
	print(f"Full Moves: {result.full_moves} | Plies: {result.total_plies} | Duration: {result.duration_seconds}s")
	if result.match_id is not None:
		print(f"Stored Match ID: {result.match_id}")
	print()

	for summary in (result.white_summary, result.black_summary):
		side = summary.color.value.capitalize()
		print(f"{side}: {summary.agent.name}")
		print(
			f"  Actions={summary.actions_total} "
			f"(regular={summary.regular_actions}, split={summary.split_actions}, merge={summary.merge_actions})"
		)
		print(
			f"  Captures={summary.capture_successes}/{summary.capture_attempts} | "
			f"Promotions={summary.promotions}"
		)
		print(
			f"  Avg Legal Actions={summary.average_legal_actions:.2f} | "
			f"Avg Live Branches={summary.average_live_branches:.2f}"
		)
		print(
			f"  Avg Material={summary.average_expected_material:.2f} | "
			f"Avg King Existence={summary.average_king_existence:.2f}"
		)
		print(
			f"  Avg Decision Time={summary.average_decision_time_ms:.2f} ms | "
			f"Material Swing={summary.expected_material_swing:.2f}"
		)
		print(f"  King Probability Swing={summary.king_probability_swing:.2f}")
		print()


def _print_batch_report(results: list) -> None:
	"""Print aggregate results for a batch simulation run."""
	if not results:
		print("No matches were run.")
		return

	result_counts: dict[str, int] = {}
	for result in results:
		key = result.winner.value if result.winner else "draw"
		result_counts[key] = result_counts.get(key, 0) + 1

	avg_full_moves = sum(result.full_moves for result in results) / len(results)
	avg_duration = sum(result.duration_seconds for result in results) / len(results)
	white_wins = result_counts.get("white", 0)
	black_wins = result_counts.get("black", 0)
	draws = result_counts.get("draw", 0)

	print("\n" + "=" * 70)
	print("  QUANTUM SIMULATION SUMMARY")
	print("=" * 70)
	print(f"Matches: {len(results)}")
	print(f"White Wins: {white_wins} | Black Wins: {black_wins} | Draws: {draws}")
	print(f"Average Full Moves: {avg_full_moves:.2f}")
	print(f"Average Duration: {avg_duration:.2f}s")
	print()

	result_type_counts: dict[str, int] = {}
	for result in results:
		result_type_counts[result.result_type] = result_type_counts.get(result.result_type, 0) + 1

	print("Result Types:")
	for result_type, count in sorted(result_type_counts.items()):
		print(f"  - {result_type}: {count}")
	print()


def _run_quantum_match(
	white: str,
	black: str,
	seed: Optional[int],
	max_full_moves: int,
	move_time_limit_ms: Optional[int],
):
	"""Run, persist, and return one bot-vs-bot match."""
	config = MatchConfig(
		white_controller_key=white,
		black_controller_key=black,
		seed=seed,
		max_full_moves=max_full_moves,
		move_time_limit_ms=move_time_limit_ms,
		notes="CLI simulation",
	)
	runner = SimulationRunner(config)
	result = runner.run()
	result.match_id = get_database().record_quantum_match(result)
	return result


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
	elif args.command == "botmatch":
		result = _run_quantum_match(
			args.white,
			args.black,
			args.seed,
			args.max_full_moves,
			args.move_time_limit_ms,
		)
		_print_single_match_report(result)
	elif args.command == "simulate":
		total_games = max(1, args.games)
		seed_source = random.Random(args.seed) if args.seed is not None else random.SystemRandom()
		results = []
		for _ in range(total_games):
			match_seed = args.seed if total_games == 1 else seed_source.randrange(2**32)
			results.append(
				_run_quantum_match(
					args.white,
					args.black,
					match_seed,
					args.max_full_moves,
					args.move_time_limit_ms,
				)
			)
		if total_games == 1:
			_print_single_match_report(results[0])
		else:
			_print_batch_report(results)
	elif args.command == "botstats":
		db_viewer.show_bot_stats(args.bot)
	elif args.command == "botleaderboard":
		db_viewer.show_bot_leaderboard(args.limit)
	elif args.command == "saved":
		db_viewer.show_saved_games()
	elif args.command == "dbstats":
		db_viewer.show_database_stats()
	else:
		parser.print_help()
