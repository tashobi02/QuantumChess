"""SQLite database manager for Quantum Chess game data."""

import sqlite3
import json
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Optional, Tuple
from contextlib import contextmanager


class GameDatabase:
	"""Manages SQLite database for game history, statistics, and saved games."""

	_COMPLETED_GAMES_WHERE = "result_type IS NOT NULL AND result_type != 'incomplete'"
	
	def __init__(self, db_path: Optional[Path] = None):
		"""Initialize database connection.
		
		Args:
			db_path: Path to database file. If None, uses default location.
		"""
		if db_path is None:
			# Default to data directory in project root
			project_root = Path(__file__).parent.parent
			data_dir = project_root / "data"
			data_dir.mkdir(exist_ok=True)
			db_path = data_dir / "quantum_chess.db"
		
		self.db_path = db_path
		self._init_database()
		self._rebuild_player_stats_from_games()
	
	@contextmanager
	def _get_connection(self):
		"""Context manager for database connections."""
		conn = sqlite3.connect(self.db_path)
		conn.row_factory = sqlite3.Row  # Enable column access by name
		try:
			yield conn
			conn.commit()
		except Exception as e:
			conn.rollback()
			raise e
		finally:
			conn.close()
	
	def _init_database(self):
		"""Create database tables if they don't exist."""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			
			# Games table - stores completed games
			cursor.execute("""
				CREATE TABLE IF NOT EXISTS games (
					id INTEGER PRIMARY KEY AUTOINCREMENT,
					start_time TEXT NOT NULL,
					end_time TEXT NOT NULL,
					duration_seconds INTEGER NOT NULL,
					winner TEXT,  -- 'white', 'black', 'draw'
					result_type TEXT,  -- 'checkmate', 'stalemate', 'resignation', etc.
					total_moves INTEGER NOT NULL,
					white_player TEXT DEFAULT 'Player 1',
					black_player TEXT DEFAULT 'Player 2',
					notes TEXT,
					created_at TEXT DEFAULT CURRENT_TIMESTAMP
				)
			""")
			
			# Moves table - stores individual moves for each game
			cursor.execute("""
				CREATE TABLE IF NOT EXISTS moves (
					id INTEGER PRIMARY KEY AUTOINCREMENT,
					game_id INTEGER NOT NULL,
					move_number INTEGER NOT NULL,
					color TEXT NOT NULL,  -- 'white' or 'black'
					notation TEXT NOT NULL,  -- algebraic notation
					from_pos TEXT NOT NULL,  -- e.g., 'e2'
					to_pos TEXT NOT NULL,  -- e.g., 'e4'
					piece_type TEXT NOT NULL,
					captured_piece TEXT,
					is_check BOOLEAN DEFAULT 0,
					is_checkmate BOOLEAN DEFAULT 0,
					timestamp TEXT,
					FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
				)
			""")
			
			# Saved games table - stores games in progress
			cursor.execute("""
				CREATE TABLE IF NOT EXISTS saved_games (
					id INTEGER PRIMARY KEY AUTOINCREMENT,
					name TEXT NOT NULL UNIQUE,
					description TEXT,
					board_state TEXT NOT NULL,  -- JSON serialized board state
					current_turn TEXT NOT NULL,
					move_count INTEGER NOT NULL,
					white_player TEXT DEFAULT 'Player 1',
					black_player TEXT DEFAULT 'Player 2',
					created_at TEXT DEFAULT CURRENT_TIMESTAMP,
					updated_at TEXT DEFAULT CURRENT_TIMESTAMP
				)
			""")
			
			# Statistics table - player statistics
			cursor.execute("""
				CREATE TABLE IF NOT EXISTS player_stats (
					id INTEGER PRIMARY KEY AUTOINCREMENT,
					player_name TEXT NOT NULL UNIQUE,
					games_played INTEGER DEFAULT 0,
					games_won INTEGER DEFAULT 0,
					games_lost INTEGER DEFAULT 0,
					games_drawn INTEGER DEFAULT 0,
					total_moves INTEGER DEFAULT 0,
					average_game_duration REAL DEFAULT 0,
					longest_game_moves INTEGER DEFAULT 0,
					shortest_game_moves INTEGER DEFAULT 0,
					last_played TEXT,
					updated_at TEXT DEFAULT CURRENT_TIMESTAMP
				)
			""")
			
			# Create indexes for better query performance
			cursor.execute("""
				CREATE INDEX IF NOT EXISTS idx_games_winner 
				ON games(winner)
			""")
			cursor.execute("""
				CREATE INDEX IF NOT EXISTS idx_moves_game_id 
				ON moves(game_id)
			""")
			cursor.execute("""
				CREATE INDEX IF NOT EXISTS idx_games_date 
				ON games(end_time)
			""")
			
			conn.commit()

	def _rebuild_player_stats_from_games(self):
		"""Rebuild derived player statistics from completed game records."""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("DELETE FROM player_stats")
			cursor.execute(f"""
				SELECT white_player, black_player, winner, total_moves, duration_seconds
				FROM games
				WHERE {self._COMPLETED_GAMES_WHERE}
			""")
			completed_games = [dict(row) for row in cursor.fetchall()]

		for game in completed_games:
			winner = game['winner']
			is_draw = winner is None
			moves = game['total_moves']
			duration = game['duration_seconds']

			self._update_player_stats(
				game['white_player'],
				winner == 'white',
				is_draw,
				moves,
				duration
			)
			self._update_player_stats(
				game['black_player'],
				winner == 'black',
				is_draw,
				moves,
				duration
			)
	
	# ============ GAME MANAGEMENT ============
	
	def start_game(self, white_player: str = "Player 1", black_player: str = "Player 2") -> int:
		"""Start a new game and return its ID.
		
		Args:
			white_player: Name of white player
			black_player: Name of black player
			
		Returns:
			Game ID
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				INSERT INTO games 
				(start_time, end_time, duration_seconds, total_moves, white_player, black_player, winner)
				VALUES (?, ?, 0, 0, ?, ?, NULL)
			""", (datetime.now().isoformat(), datetime.now().isoformat(), white_player, black_player))
			return cursor.lastrowid
	
	def complete_game(self, game_id: int, winner: Optional[str], result_type: str, 
	                  total_moves: int, duration_seconds: int, notes: Optional[str] = None):
		"""Mark a game as completed.
		
		Args:
			game_id: Game ID
			winner: 'white', 'black', or None for draw
			result_type: 'checkmate', 'stalemate', etc.
			total_moves: Total number of moves
			duration_seconds: Game duration in seconds
			notes: Optional game notes
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				UPDATE games
				SET end_time = ?,
				    duration_seconds = ?,
				    winner = ?,
				    result_type = ?,
				    total_moves = ?,
				    notes = ?
				WHERE id = ?
			""", (datetime.now().isoformat(), duration_seconds, winner, 
			      result_type, total_moves, notes, game_id))
			
			# Get player names
			cursor.execute("SELECT white_player, black_player FROM games WHERE id = ?", (game_id,))
			row = cursor.fetchone()
			white_player = row['white_player'] if row else None
			black_player = row['black_player'] if row else None
		
		# Update player statistics for truly completed games only.
		# Incomplete/aborted sessions should not be counted as draws.
		is_completed = bool(result_type) and result_type != "incomplete"
		if row and is_completed:
			is_draw = winner is None
			self._update_player_stats(white_player, winner == 'white', is_draw, 
			                         total_moves, duration_seconds)
			self._update_player_stats(black_player, winner == 'black', is_draw, 
			                         total_moves, duration_seconds)
	
	def record_move(self, game_id: int, move_number: int, color: str, notation: str,
	                from_pos: str, to_pos: str, piece_type: str, 
	                captured_piece: Optional[str] = None,
	                is_check: bool = False, is_checkmate: bool = False):
		"""Record a move in the database.
		
		Args:
			game_id: Game ID
			move_number: Move number (1, 2, 3, ...)
			color: 'white' or 'black'
			notation: Algebraic notation
			from_pos: Starting position (e.g., 'e2')
			to_pos: Ending position (e.g., 'e4')
			piece_type: Type of piece moved
			captured_piece: Type of piece captured, if any
			is_check: Whether move results in check
			is_checkmate: Whether move results in checkmate
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				INSERT INTO moves 
				(game_id, move_number, color, notation, from_pos, to_pos, 
				 piece_type, captured_piece, is_check, is_checkmate, timestamp)
				VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
			""", (game_id, move_number, color, notation, from_pos, to_pos,
			      piece_type, captured_piece, is_check, is_checkmate,
			      datetime.now().isoformat()))
	
	def get_game_moves(self, game_id: int) -> List[Dict]:
		"""Get all moves for a game.
		
		Args:
			game_id: Game ID
			
		Returns:
			List of move dictionaries
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				SELECT * FROM moves 
				WHERE game_id = ? 
				ORDER BY move_number
			""", (game_id,))
			return [dict(row) for row in cursor.fetchall()]
	
	def get_recent_games(self, limit: int = 10) -> List[Dict]:
		"""Get most recent games.
		
		Args:
			limit: Maximum number of games to return
			
		Returns:
			List of game dictionaries
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				SELECT * FROM games 
				WHERE """ + self._COMPLETED_GAMES_WHERE + """
				ORDER BY end_time DESC 
				LIMIT ?
			""", (limit,))
			return [dict(row) for row in cursor.fetchall()]
	
	def get_game_by_id(self, game_id: int) -> Optional[Dict]:
		"""Get a game by ID.
		
		Args:
			game_id: Game ID
			
		Returns:
			Game dictionary or None
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("SELECT * FROM games WHERE id = ?", (game_id,))
			row = cursor.fetchone()
			return dict(row) if row else None
	
	# ============ SAVED GAMES ============
	
	def save_game_state(self, name: str, board_state: Dict, current_turn: str,
	                    move_count: int, white_player: str = "Player 1",
	                    black_player: str = "Player 2", description: str = ""):
		"""Save current game state for later loading.
		
		Args:
			name: Unique name for saved game
			board_state: Serialized board state
			current_turn: 'white' or 'black'
			move_count: Current move count
			white_player: White player name
			black_player: Black player name
			description: Optional description
		"""
		board_json = json.dumps(board_state)
		
		with self._get_connection() as conn:
			cursor = conn.cursor()
			try:
				cursor.execute("""
					INSERT INTO saved_games 
					(name, description, board_state, current_turn, move_count, 
					 white_player, black_player)
					VALUES (?, ?, ?, ?, ?, ?, ?)
				""", (name, description, board_json, current_turn, move_count,
				      white_player, black_player))
			except sqlite3.IntegrityError:
				# Update existing saved game
				cursor.execute("""
					UPDATE saved_games
					SET board_state = ?, current_turn = ?, move_count = ?,
					    white_player = ?, black_player = ?, description = ?,
					    updated_at = ?
					WHERE name = ?
				""", (board_json, current_turn, move_count, white_player, 
				      black_player, description, datetime.now().isoformat(), name))
	
	def load_game_state(self, name: str) -> Optional[Dict]:
		"""Load a saved game state.
		
		Args:
			name: Name of saved game
			
		Returns:
			Saved game dictionary or None
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("SELECT * FROM saved_games WHERE name = ?", (name,))
			row = cursor.fetchone()
			if row:
				game_dict = dict(row)
				game_dict['board_state'] = json.loads(game_dict['board_state'])
				return game_dict
			return None
	
	def delete_saved_game(self, name: str):
		"""Delete a saved game.
		
		Args:
			name: Name of saved game to delete
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("DELETE FROM saved_games WHERE name = ?", (name,))
	
	def list_saved_games(self) -> List[Dict]:
		"""Get list of all saved games.
		
		Returns:
			List of saved game dictionaries (without board state)
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				SELECT id, name, description, current_turn, move_count,
				       white_player, black_player, created_at, updated_at
				FROM saved_games
				ORDER BY updated_at DESC
			""")
			return [dict(row) for row in cursor.fetchall()]
	
	# ============ STATISTICS ============
	
	def _update_player_stats(self, player_name: str, won: bool, draw: bool,
	                         moves: int, duration: int):
		"""Update player statistics after a game.
		
		Args:
			player_name: Player name
			won: Whether player won
			draw: Whether game was a draw
			moves: Number of moves in game
			duration: Game duration in seconds
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			
			# Get current stats
			cursor.execute("""
				SELECT * FROM player_stats WHERE player_name = ?
			""", (player_name,))
			row = cursor.fetchone()
			
			if row:
				stats = dict(row)
				games_played = stats['games_played'] + 1
				games_won = stats['games_won'] + (1 if won else 0)
				games_lost = stats['games_lost'] + (1 if not won and not draw else 0)
				games_drawn = stats['games_drawn'] + (1 if draw else 0)
				total_moves = stats['total_moves'] + moves
				
				# Calculate average duration
				total_duration = stats['average_game_duration'] * stats['games_played'] + duration
				avg_duration = total_duration / games_played
				
				# Update longest/shortest games
				longest = max(stats['longest_game_moves'], moves)
				shortest = min(stats['shortest_game_moves'], moves) if stats['shortest_game_moves'] > 0 else moves
				
				cursor.execute("""
					UPDATE player_stats
					SET games_played = ?, games_won = ?, games_lost = ?, games_drawn = ?,
					    total_moves = ?, average_game_duration = ?,
					    longest_game_moves = ?, shortest_game_moves = ?,
					    last_played = ?, updated_at = ?
					WHERE player_name = ?
				""", (games_played, games_won, games_lost, games_drawn,
				      total_moves, avg_duration, longest, shortest,
				      datetime.now().isoformat(), datetime.now().isoformat(),
				      player_name))
			else:
				# Create new player stats
				cursor.execute("""
					INSERT INTO player_stats
					(player_name, games_played, games_won, games_lost, games_drawn,
					 total_moves, average_game_duration, longest_game_moves, shortest_game_moves,
					 last_played)
					VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
				""", (player_name, 1 if won else 0, 1 if not won and not draw else 0,
				      1 if draw else 0, moves, duration, moves, moves,
				      datetime.now().isoformat()))
	
	def get_player_stats(self, player_name: str) -> Optional[Dict]:
		"""Get statistics for a player.
		
		Args:
			player_name: Player name
			
		Returns:
			Statistics dictionary or None
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("SELECT * FROM player_stats WHERE player_name = ?", (player_name,))
			row = cursor.fetchone()
			return dict(row) if row else None
	
	def get_all_players_stats(self) -> List[Dict]:
		"""Get statistics for all players.
		
		Returns:
			List of player statistics dictionaries
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				SELECT * FROM player_stats 
				ORDER BY games_won DESC, games_played DESC
			""")
			return [dict(row) for row in cursor.fetchall()]
	
	def get_leaderboard(self, limit: int = 10) -> List[Dict]:
		"""Get top players by wins.
		
		Args:
			limit: Maximum number of players to return
			
		Returns:
			List of player statistics dictionaries
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("""
				SELECT * FROM player_stats 
				WHERE games_played > 0
				ORDER BY games_won DESC, games_played DESC
				LIMIT ?
			""", (limit,))
			return [dict(row) for row in cursor.fetchall()]
	
	# ============ UTILITY METHODS ============
	
	def clear_all_data(self):
		"""Clear all data from database (use with caution!)."""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			cursor.execute("DELETE FROM moves")
			cursor.execute("DELETE FROM games")
			cursor.execute("DELETE FROM saved_games")
			cursor.execute("DELETE FROM player_stats")
	
	def get_database_stats(self) -> Dict:
		"""Get database statistics.
		
		Returns:
			Dictionary with counts of various entities
		"""
		with self._get_connection() as conn:
			cursor = conn.cursor()
			
			cursor.execute("""
				SELECT COUNT(*) as count
				FROM games
				WHERE """ + self._COMPLETED_GAMES_WHERE + """
			""")
			completed_games = cursor.fetchone()['count']
			
			cursor.execute("SELECT COUNT(*) as count FROM saved_games")
			saved_games = cursor.fetchone()['count']
			
			cursor.execute("SELECT COUNT(*) as count FROM player_stats")
			players = cursor.fetchone()['count']
			
			cursor.execute("SELECT COUNT(*) as count FROM moves")
			total_moves = cursor.fetchone()['count']
			
			return {
				'completed_games': completed_games,
				'saved_games': saved_games,
				'players': players,
				'total_moves': total_moves
			}


# Singleton instance
_database: Optional[GameDatabase] = None


def get_database() -> GameDatabase:
	"""Get or create the database singleton."""
	global _database
	if _database is None:
		_database = GameDatabase()
	return _database
