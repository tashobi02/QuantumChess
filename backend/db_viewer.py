"""CLI utility to view game history and statistics from database."""

import sys
from backend.database import get_database
from datetime import datetime


def format_duration(seconds: int) -> str:
	"""Format duration in seconds to MM:SS format."""
	minutes = seconds // 60
	secs = seconds % 60
	return f"{minutes:02d}:{secs:02d}"


def print_section_header(title: str):
	"""Print a section header."""
	print(f"\n{'='*60}")
	print(f"  {title}")
	print(f"{'='*60}\n")


def show_recent_games(limit: int = 10):
	"""Display recent games."""
	db = get_database()
	games = db.get_recent_games(limit)
	
	print_section_header("RECENT GAMES")
	
	if not games:
		print("No games found.\n")
		return
	
	for game in games:
		game_id = game['id']
		winner = game['winner'] if game['winner'] else 'Draw'
		result = game['result_type']
		moves = game['total_moves']
		duration = format_duration(game['duration_seconds'])
		date = datetime.fromisoformat(game['end_time']).strftime('%Y-%m-%d %H:%M')
		white = game['white_player']
		black = game['black_player']
		
		print(f"Game #{game_id} - {date}")
		print(f"  {white} (White) vs {black} (Black)")
		print(f"  Winner: {winner.capitalize()} by {result}")
		print(f"  Moves: {moves} | Duration: {duration}")
		print()


def show_player_stats(player_name: str = None):
	"""Display player statistics."""
	db = get_database()
	
	if player_name:
		stats = db.get_player_stats(player_name)
		players = [stats] if stats else []
		title = f"STATS FOR {player_name.upper()}"
	else:
		players = db.get_all_players_stats()
		title = "ALL PLAYER STATISTICS"
	
	if player_name and not players:
		print(f"No statistics found for {player_name}.\n", file=sys.stderr)
		return False
	
	print_section_header(title)
	
	if not players:
		print("No statistics found.\n")
		return
	
	for stats in players:
		name = stats['player_name']
		games = stats['games_played']
		won = stats['games_won']
		lost = stats['games_lost']
		drawn = stats['games_drawn']
		avg_duration = format_duration(int(stats['average_game_duration']))
		longest = stats['longest_game_moves']
		shortest = stats['shortest_game_moves']
		
		win_rate = (won / games * 100) if games > 0 else 0
		
		print(f"{name}")
		print(f"  Games Played: {games} | Won: {won} | Lost: {lost} | Drawn: {drawn}")
		print(f"  Win Rate: {win_rate:.1f}%")
		print(f"  Average Game Duration: {avg_duration}")
		print(f"  Longest Game: {longest} moves | Shortest: {shortest} moves")
		print()


def show_leaderboard(limit: int = 10):
	"""Display top players leaderboard."""
	db = get_database()
	leaders = db.get_leaderboard(limit)
	
	print_section_header(f"TOP {limit} PLAYERS (BY WINS)")
	
	if not leaders:
		print("No players found.\n")
		return
	
	print(f"{'Rank':<6} {'Player':<20} {'Wins':<8} {'Games':<8} {'Win Rate':<10}")
	print("-" * 60)
	
	for i, stats in enumerate(leaders, 1):
		name = stats['player_name']
		won = stats['games_won']
		games = stats['games_played']
		win_rate = (won / games * 100) if games > 0 else 0
		
		print(f"{i:<6} {name:<20} {won:<8} {games:<8} {win_rate:>6.1f}%")
	
	print()


def show_game_details(game_id: int):
	"""Display detailed information about a specific game."""
	db = get_database()
	game = db.get_game_by_id(game_id)
	
	if not game:
		print(f"Game #{game_id} not found.\n", file=sys.stderr)
		return False
	
	print_section_header(f"GAME #{game_id} DETAILS")
	
	white = game['white_player']
	black = game['black_player']
	result = game['result_type']
	outcome = f"{game['winner'].capitalize()} wins" if game['winner'] else "Draw"
	moves_count = game['total_moves']
	duration = format_duration(game['duration_seconds'])
	start_time = datetime.fromisoformat(game['start_time']).strftime('%Y-%m-%d %H:%M:%S')
	end_time = datetime.fromisoformat(game['end_time']).strftime('%Y-%m-%d %H:%M:%S')
	
	print(f"Players: {white} (White) vs {black} (Black)")
	print(f"Result: {outcome} by {result}")
	print(f"Duration: {duration} ({moves_count} moves)")
	print(f"Started: {start_time}")
	print(f"Ended: {end_time}")
	
	if game.get('notes'):
		print(f"Notes: {game['notes']}")
	
	# Get moves
	moves = db.get_game_moves(game_id)
	
	if moves:
		print(f"\n{'Move':<6} {'Color':<8} {'Notation':<12} {'From':<6} {'To':<6} {'Check/Mate':<12}")
		print("-" * 60)
		
		for move in moves[:20]:  # Show first 20 moves
			move_num = move['move_number']
			color = move['color'].capitalize()
			notation = move['notation']
			from_pos = move['from_pos']
			to_pos = move['to_pos']
			check_mate = 'Checkmate!' if move['is_checkmate'] else ('Check' if move['is_check'] else '')
			
			print(f"{move_num:<6} {color:<8} {notation:<12} {from_pos:<6} {to_pos:<6} {check_mate:<12}")
		
		if len(moves) > 20:
			print(f"\n... and {len(moves) - 20} more moves")
	
	print()


def show_database_stats():
	"""Display database statistics."""
	db = get_database()
	stats = db.get_database_stats()
	
	print_section_header("DATABASE STATISTICS")
	
	print(f"Completed Games: {stats['completed_games']}")
	print(f"Saved Games: {stats['saved_games']}")
	print(f"Players: {stats['players']}")
	print(f"Total Moves Recorded: {stats['total_moves']}")
	if 'quantum_matches' in stats:
		print(f"Quantum Matches: {stats['quantum_matches']}")
	if 'quantum_bots' in stats:
		print(f"Tracked Bots: {stats['quantum_bots']}")
	print()


def show_saved_games():
	"""Display list of saved games."""
	db = get_database()
	saved_games = db.list_saved_games()
	
	print_section_header("SAVED GAMES")
	
	if not saved_games:
		print("No saved games found.\n")
		return
	
	for save in saved_games:
		name = save['name']
		desc = save['description'] or "No description"
		turn = save['current_turn']
		moves = save['move_count']
		white = save['white_player']
		black = save['black_player']
		updated = datetime.fromisoformat(save['updated_at']).strftime('%Y-%m-%d %H:%M')
		
		print(f"{name}")
		print(f"  {white} (White) vs {black} (Black)")
		print(f"  Current turn: {turn.capitalize()} | Moves: {moves}")
		print(f"  {desc}")
		print(f"  Last updated: {updated}")
		print()


def show_bot_stats(agent_name: str = None):
	"""Display derived quantum bot statistics."""
	db = get_database()
	bots = db.get_quantum_bot_stats(agent_name)

	if agent_name and not bots:
		print(f"No bot statistics found for {agent_name}.\n", file=sys.stderr)
		return False

	print_section_header(f"BOT STATS FOR {agent_name.upper()}" if agent_name else "QUANTUM BOT STATISTICS")

	if not bots:
		print("No bot statistics found.\n")
		return

	for stats in bots:
		matches = stats['matches_played']
		wins = stats['matches_won']
		losses = stats['matches_lost']
		draws = stats['matches_drawn']
		win_rate = (wins / matches * 100.0) if matches else 0.0
		capture_rate = (
			stats['capture_successes'] / stats['capture_attempts'] * 100.0
			if stats['capture_attempts']
			else 0.0
		)

		print(f"{stats['agent_name']} ({stats['strategy_name']} {stats['version']})")
		print(f"  Matches: {matches} | Won: {wins} | Lost: {losses} | Drawn: {draws}")
		print(f"  Self-play matches (not counted above): {stats['self_play_matches']}")
		print(f"  Win Rate: {win_rate:.1f}% | Avg Full Moves: {stats['average_full_moves']:.2f}")
		print(f"  Actions: {stats['actions_total']} | Promotions: {stats['promotions']}")
		print(
			f"  Capture Success: {stats['capture_successes']}/{stats['capture_attempts']} "
			f"({capture_rate:.1f}%)"
		)
		print(
			f"  Avg Legal Actions: {stats['average_legal_actions']:.2f} | "
			f"Avg Live Branches: {stats['average_live_branches']:.2f}"
		)
		print(
			f"  Avg Material: {stats['average_expected_material']:.2f} | "
			f"Avg King Existence: {stats['average_king_existence']:.2f}"
		)
		print(
			f"  Avg Decision Time: {stats['average_decision_time_ms']:.2f} ms | "
			f"Material Swing: {stats['average_expected_material_swing']:.2f}"
		)
		print(
			f"  King Probability Swing: {stats['average_king_probability_swing']:.2f}"
		)
		print()


def show_bot_leaderboard(limit: int = 10):
	"""Display the top quantum bots by wins."""
	db = get_database()
	bots = db.get_quantum_bot_leaderboard(limit)

	print_section_header(f"TOP {limit} QUANTUM BOTS")

	if not bots:
		print("No bot statistics found.\n")
		return

	bot_names = [
		f"{stats['agent_name']} ({stats['strategy_name']} {stats['version']})" for stats in bots
	]
	# Sized to the rows shown: the CLI accepts any time limit, so a label has no fixed maximum.
	width = max(24, *map(len, bot_names))
	print(f"{'Rank':<6} {'Bot':<{width}} {'Wins':<8} {'Matches':<9} {'Win Rate':<10}")
	print("-" * (width + 46))

	for index, (stats, bot_name) in enumerate(zip(bots, bot_names), 1):
		matches = stats['matches_played']
		win_rate = (stats['matches_won'] / matches * 100.0) if matches else 0.0
		print(
			f"{index:<6} {bot_name:<{width}} {stats['matches_won']:<8} "
			f"{matches:<9} {win_rate:>6.1f}%"
		)

	print()


def print_usage():
	"""Print usage information."""
	print("\nQuantum Chess Database Viewer")
	print("\nUsage:")
	print("  python -m backend.db_viewer <command> [options]")
	print("\nCommands:")
	print("  games [N]          - Show N recent games (default: 10)")
	print("  game <ID>          - Show details for game #ID")
	print("  stats [player]     - Show statistics for player or all players")
	print("  leaderboard [N]    - Show top N players (default: 10)")
	print("  saved              - Show saved games")
	print("  dbstats            - Show database statistics")
	print("  botstats [bot]     - Show statistics for one bot or all bots")
	print("  botleaderboard [N] - Show top N bots (default: 10)")
	print("  rebuild-stats      - Recompute statistics from stored games and matches")
	print("\nExamples:")
	print("  python -m backend.db_viewer games 5")
	print("  python -m backend.db_viewer game 1")
	print("  python -m backend.db_viewer stats 'Player 1'")
	print("  python -m backend.db_viewer leaderboard")
	print()


# Most arguments each command takes; extras are rejected before the database is touched.
_MAX_ARGS = {
	'games': 1, 'game': 1, 'stats': 1, 'leaderboard': 1, 'saved': 0, 'dbstats': 0,
	'botstats': 1, 'botleaderboard': 1, 'rebuild-stats': 0,
}


def _limit_arg() -> int:
	"""Return the optional row limit, exiting on values below 1."""
	limit = int(sys.argv[2]) if len(sys.argv) > 2 else 10
	if limit < 1:
		# SQLite reads a negative LIMIT as "no limit".
		print("Error: limit must be at least 1", file=sys.stderr)
		sys.exit(1)
	return limit


def main():
	"""Main entry point for database viewer."""
	if len(sys.argv) < 2 or sys.argv[1] in ('--help', '-h'):
		print_usage()
		return
	
	command = sys.argv[1].lower()
	found = None
	
	if len(sys.argv) - 2 > _MAX_ARGS.get(command, len(sys.argv)):
		print(f"Error: too many arguments for {command}", file=sys.stderr)
		sys.exit(1)
	
	try:
		if command == 'games':
			show_recent_games(_limit_arg())
		
		elif command == 'game':
			if len(sys.argv) < 3:
				print("Error: Game ID required", file=sys.stderr)
				print("Usage: python -m backend.db_viewer game <ID>", file=sys.stderr)
				sys.exit(1)
			game_id = int(sys.argv[2])
			found = show_game_details(game_id)
		
		elif command == 'stats':
			player = sys.argv[2] if len(sys.argv) > 2 else None
			found = show_player_stats(player)
		
		elif command == 'leaderboard':
			show_leaderboard(_limit_arg())
		
		elif command == 'saved':
			show_saved_games()
		
		elif command == 'dbstats':
			show_database_stats()
		
		elif command == 'botstats':
			bot = sys.argv[2] if len(sys.argv) > 2 else None
			found = show_bot_stats(bot)
		
		elif command == 'botleaderboard':
			show_bot_leaderboard(_limit_arg())
		
		elif command == 'rebuild-stats':
			get_database().rebuild_stats()
			print("Statistics rebuilt from stored games and matches.")
		
		else:
			print(f"Unknown command: {command}", file=sys.stderr)
			print("Run 'python -m backend.db_viewer --help' for usage.", file=sys.stderr)
			sys.exit(1)
	
	except Exception as e:
		print(f"Error: {e}", file=sys.stderr)
		import traceback
		traceback.print_exc()
		sys.exit(1)
	
	if found is False:
		sys.exit(1)


if __name__ == "__main__":
	main()
