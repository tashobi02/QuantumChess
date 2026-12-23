"""SQLite database manager for Quantum Chess game data."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional


class GameDatabase:
    """Manages SQLite persistence for classical and quantum match data."""

    _COMPLETED_GAMES_WHERE = "result_type IS NOT NULL AND result_type != 'incomplete'"
    _COMPLETED_QUANTUM_MATCHES_WHERE = (
        "result_type IS NOT NULL AND result_type NOT IN ('aborted', 'incomplete')"
    )
    # Derived rows plus the self-play count, which is computed on read (it has no column).
    _SELECT_AGENT_STATS = f"""
        SELECT s.*, (
            SELECT COUNT(*) FROM quantum_matches
            WHERE white_agent_id = s.agent_id AND black_agent_id = s.agent_id
              AND {_COMPLETED_QUANTUM_MATCHES_WHERE}
        ) AS self_play_matches
        FROM quantum_agent_stats s
    """

    def __init__(self, db_path: Optional[Path] = None):
        """Initialize database connection."""
        if db_path is None:
            project_root = Path(__file__).parent.parent
            data_dir = project_root / "data"
            data_dir.mkdir(exist_ok=True)
            db_path = data_dir / "quantum_chess.db"

        self.db_path = db_path
        self._init_database()

    def rebuild_stats(self):
        """Recompute all derived statistics from the stored games and matches, all or nothing."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            self._rebuild_player_stats_from_games(cursor)
            self._rebuild_quantum_agent_stats_from_matches(cursor)

    @contextmanager
    def _get_connection(self):
        """Yield a connection with transaction handling and row access by name."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception as exc:
            conn.rollback()
            raise exc
        finally:
            conn.close()

    def _init_database(self):
        """Create database tables if they do not exist."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    winner TEXT,
                    result_type TEXT,
                    total_moves INTEGER NOT NULL,
                    white_player TEXT DEFAULT 'Player 1',
                    black_player TEXT DEFAULT 'Player 2',
                    notes TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS moves (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_id INTEGER NOT NULL,
                    move_number INTEGER NOT NULL,
                    color TEXT NOT NULL,
                    notation TEXT NOT NULL,
                    from_pos TEXT NOT NULL,
                    to_pos TEXT NOT NULL,
                    piece_type TEXT NOT NULL,
                    captured_piece TEXT,
                    is_check BOOLEAN DEFAULT 0,
                    is_checkmate BOOLEAN DEFAULT 0,
                    timestamp TEXT,
                    FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_games (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    description TEXT,
                    board_state TEXT NOT NULL,
                    current_turn TEXT NOT NULL,
                    move_count INTEGER NOT NULL,
                    white_player TEXT DEFAULT 'Player 1',
                    black_player TEXT DEFAULT 'Player 2',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                """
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
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS agents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    strategy_name TEXT NOT NULL DEFAULT '',
                    version TEXT NOT NULL DEFAULT '',
                    config_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(name, kind, strategy_name, version)
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS quantum_matches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_time TEXT NOT NULL,
                    end_time TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    seed INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    white_agent_id INTEGER NOT NULL,
                    black_agent_id INTEGER NOT NULL,
                    winner TEXT,
                    result_type TEXT,
                    full_moves INTEGER NOT NULL,
                    total_plies INTEGER NOT NULL,
                    final_board_state TEXT NOT NULL,
                    notes TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (white_agent_id) REFERENCES agents(id) ON DELETE RESTRICT,
                    FOREIGN KEY (black_agent_id) REFERENCES agents(id) ON DELETE RESTRICT
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS quantum_match_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    match_id INTEGER NOT NULL,
                    ply_number INTEGER NOT NULL,
                    color TEXT NOT NULL,
                    action_kind TEXT NOT NULL,
                    piece_id TEXT NOT NULL,
                    source_squares TEXT NOT NULL,
                    target_squares TEXT NOT NULL,
                    notation TEXT NOT NULL,
                    capture_succeeded BOOLEAN,
                    promoted_piece_id TEXT,
                    decision_time_ms REAL DEFAULT 0,
                    chosen_score REAL,
                    events_json TEXT NOT NULL DEFAULT '[]',
                    board_state_json TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    FOREIGN KEY (match_id) REFERENCES quantum_matches(id) ON DELETE CASCADE
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS quantum_agent_match_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    match_id INTEGER NOT NULL,
                    agent_id INTEGER NOT NULL,
                    color TEXT NOT NULL,
                    won BOOLEAN NOT NULL DEFAULT 0,
                    lost BOOLEAN NOT NULL DEFAULT 0,
                    drawn BOOLEAN NOT NULL DEFAULT 0,
                    actions_total INTEGER DEFAULT 0,
                    regular_actions INTEGER DEFAULT 0,
                    split_actions INTEGER DEFAULT 0,
                    merge_actions INTEGER DEFAULT 0,
                    capture_attempts INTEGER DEFAULT 0,
                    capture_successes INTEGER DEFAULT 0,
                    promotions INTEGER DEFAULT 0,
                    average_legal_actions REAL DEFAULT 0,
                    average_live_branches REAL DEFAULT 0,
                    average_expected_material REAL DEFAULT 0,
                    average_king_existence REAL DEFAULT 0,
                    average_decision_time_ms REAL DEFAULT 0,
                    expected_material_swing REAL DEFAULT 0,
                    king_probability_swing REAL DEFAULT 0,
                    full_moves INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(match_id, agent_id, color),
                    FOREIGN KEY (match_id) REFERENCES quantum_matches(id) ON DELETE CASCADE,
                    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
                )
                """
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS quantum_agent_stats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_id INTEGER NOT NULL UNIQUE,
                    agent_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    strategy_name TEXT NOT NULL DEFAULT '',
                    version TEXT NOT NULL DEFAULT '',
                    matches_played INTEGER DEFAULT 0,
                    matches_won INTEGER DEFAULT 0,
                    matches_lost INTEGER DEFAULT 0,
                    matches_drawn INTEGER DEFAULT 0,
                    actions_total INTEGER DEFAULT 0,
                    regular_actions INTEGER DEFAULT 0,
                    split_actions INTEGER DEFAULT 0,
                    merge_actions INTEGER DEFAULT 0,
                    capture_attempts INTEGER DEFAULT 0,
                    capture_successes INTEGER DEFAULT 0,
                    promotions INTEGER DEFAULT 0,
                    average_full_moves REAL DEFAULT 0,
                    average_legal_actions REAL DEFAULT 0,
                    average_live_branches REAL DEFAULT 0,
                    average_expected_material REAL DEFAULT 0,
                    average_king_existence REAL DEFAULT 0,
                    average_decision_time_ms REAL DEFAULT 0,
                    average_expected_material_swing REAL DEFAULT 0,
                    average_king_probability_swing REAL DEFAULT 0,
                    last_played TEXT,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (agent_id) REFERENCES agents(id) ON DELETE CASCADE
                )
                """
            )

            cursor.execute("CREATE INDEX IF NOT EXISTS idx_games_winner ON games(winner)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_moves_game_id ON moves(game_id)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_games_date ON games(end_time)")
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_quantum_matches_end_time ON quantum_matches(end_time)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_quantum_match_actions_match_id ON quantum_match_actions(match_id)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_quantum_agent_match_stats_agent_id ON quantum_agent_match_stats(agent_id)"
            )

    def _rebuild_player_stats_from_games(self, cursor: sqlite3.Cursor):
        """Rebuild derived classical player stats from completed game records."""
        cursor.execute("DELETE FROM player_stats")
        cursor.execute(
            f"""
            INSERT INTO player_stats (
                player_name, games_played, games_won, games_lost, games_drawn,
                total_moves, average_game_duration,
                longest_game_moves, shortest_game_moves, last_played
            )
            SELECT
                player, COUNT(*), SUM(winner IS side),
                SUM(winner IS NOT NULL AND winner IS NOT side), SUM(winner IS NULL),
                SUM(total_moves), AVG(duration_seconds),
                MAX(total_moves), MIN(total_moves), MAX(end_time)
            FROM (
                SELECT white_player AS player, 'white' AS side,
                       winner, total_moves, duration_seconds, end_time
                FROM games
                WHERE {self._COMPLETED_GAMES_WHERE}
                UNION ALL
                SELECT black_player, 'black', winner, total_moves, duration_seconds, end_time
                FROM games
                WHERE {self._COMPLETED_GAMES_WHERE}
            )
            GROUP BY player
            """
        )

    def _rebuild_quantum_agent_stats_from_matches(self, cursor: sqlite3.Cursor):
        """Rebuild derived quantum agent stats from completed quantum matches."""
        cursor.execute("DELETE FROM quantum_agent_stats")
        cursor.execute(
            f"""
            SELECT
                a.id AS agent_id,
                a.name AS agent_name,
                a.kind AS kind,
                a.strategy_name AS strategy_name,
                a.version AS version,
                q.end_time AS end_time,
                q.white_agent_id = q.black_agent_id AS self_play,
                s.*
            FROM quantum_agent_match_stats s
            JOIN agents a ON a.id = s.agent_id
            JOIN quantum_matches q ON q.id = s.match_id
            WHERE {self._COMPLETED_QUANTUM_MATCHES_WHERE}
            """
        )
        rows = [dict(row) for row in cursor.fetchall()]

        grouped: dict[int, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(row["agent_id"], []).append(row)

        for agent_id, agent_rows in grouped.items():
            # Self-play has no opponent: left out of the match record, kept in the action figures.
            versus_rows = [row for row in agent_rows if not row["self_play"]]
            matches_played = len(versus_rows)
            matches_won = sum(int(row["won"]) for row in versus_rows)
            matches_lost = sum(int(row["lost"]) for row in versus_rows)
            matches_drawn = sum(int(row["drawn"]) for row in versus_rows)
            # One row per side played, so self-play contributes two.
            sides_played = len(agent_rows)
            actions_total = sum(row["actions_total"] for row in agent_rows)
            regular_actions = sum(row["regular_actions"] for row in agent_rows)
            split_actions = sum(row["split_actions"] for row in agent_rows)
            merge_actions = sum(row["merge_actions"] for row in agent_rows)
            capture_attempts = sum(row["capture_attempts"] for row in agent_rows)
            capture_successes = sum(row["capture_successes"] for row in agent_rows)
            promotions = sum(row["promotions"] for row in agent_rows)
            full_moves_by_match = {row["match_id"]: row["full_moves"] for row in agent_rows}
            average_full_moves = sum(full_moves_by_match.values()) / len(full_moves_by_match)
            average_legal_actions = sum(row["average_legal_actions"] for row in agent_rows) / sides_played
            average_live_branches = sum(row["average_live_branches"] for row in agent_rows) / sides_played
            average_expected_material = (
                sum(row["average_expected_material"] for row in agent_rows) / sides_played
            )
            average_king_existence = (
                sum(row["average_king_existence"] for row in agent_rows) / sides_played
            )
            average_decision_time_ms = (
                sum(row["average_decision_time_ms"] for row in agent_rows) / sides_played
            )
            average_expected_material_swing = (
                sum(row["expected_material_swing"] for row in agent_rows) / sides_played
            )
            average_king_probability_swing = (
                sum(row["king_probability_swing"] for row in agent_rows) / sides_played
            )
            last_played = max(row["end_time"] for row in agent_rows)
            first_row = agent_rows[0]
            cursor.execute(
                """
                INSERT INTO quantum_agent_stats (
                    agent_id, agent_name, kind, strategy_name, version,
                    matches_played, matches_won, matches_lost, matches_drawn,
                    actions_total, regular_actions, split_actions, merge_actions,
                    capture_attempts, capture_successes, promotions,
                    average_full_moves, average_legal_actions, average_live_branches,
                    average_expected_material, average_king_existence,
                    average_decision_time_ms, average_expected_material_swing,
                    average_king_probability_swing, last_played, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    agent_id,
                    first_row["agent_name"],
                    first_row["kind"],
                    first_row["strategy_name"],
                    first_row["version"],
                    matches_played,
                    matches_won,
                    matches_lost,
                    matches_drawn,
                    actions_total,
                    regular_actions,
                    split_actions,
                    merge_actions,
                    capture_attempts,
                    capture_successes,
                    promotions,
                    average_full_moves,
                    average_legal_actions,
                    average_live_branches,
                    average_expected_material,
                    average_king_existence,
                    average_decision_time_ms,
                    average_expected_material_swing,
                    average_king_probability_swing,
                    last_played,
                    datetime.now().isoformat(),
                ),
            )

    # ============ CLASSICAL GAME MANAGEMENT ============

    def start_game(self, white_player: str = "Player 1", black_player: str = "Player 2") -> int:
        """Start a new tracked classical game and return its row id."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO games
                (start_time, end_time, duration_seconds, total_moves, white_player, black_player, winner)
                VALUES (?, ?, 0, 0, ?, ?, NULL)
                """,
                (datetime.now().isoformat(), datetime.now().isoformat(), white_player, black_player),
            )
            return cursor.lastrowid

    def complete_game(
        self,
        game_id: int,
        winner: Optional[str],
        result_type: str,
        total_moves: int,
        duration_seconds: int,
        notes: Optional[str] = None,
    ):
        """Mark a classical tracked game as completed."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE games
                SET end_time = ?,
                    duration_seconds = ?,
                    winner = ?,
                    result_type = ?,
                    total_moves = ?,
                    notes = ?
                WHERE id = ?
                """,
                (
                    datetime.now().isoformat(),
                    duration_seconds,
                    winner,
                    result_type,
                    total_moves,
                    notes,
                    game_id,
                ),
            )
            cursor.execute("SELECT white_player, black_player FROM games WHERE id = ?", (game_id,))
            row = cursor.fetchone()
            white_player = row["white_player"] if row else None
            black_player = row["black_player"] if row else None

            is_completed = bool(result_type) and result_type != "incomplete"
            if row and is_completed:
                is_draw = winner is None
                self._update_player_stats(
                    cursor,
                    white_player,
                    winner == "white",
                    is_draw,
                    total_moves,
                    duration_seconds,
                )
                self._update_player_stats(
                    cursor,
                    black_player,
                    winner == "black",
                    is_draw,
                    total_moves,
                    duration_seconds,
                )

    def record_move(
        self,
        game_id: int,
        move_number: int,
        color: str,
        notation: str,
        from_pos: str,
        to_pos: str,
        piece_type: str,
        captured_piece: Optional[str] = None,
        is_check: bool = False,
        is_checkmate: bool = False,
    ):
        """Record one classical move in the database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO moves
                (game_id, move_number, color, notation, from_pos, to_pos,
                 piece_type, captured_piece, is_check, is_checkmate, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    game_id,
                    move_number,
                    color,
                    notation,
                    from_pos,
                    to_pos,
                    piece_type,
                    captured_piece,
                    is_check,
                    is_checkmate,
                    datetime.now().isoformat(),
                ),
            )

    def get_game_moves(self, game_id: int) -> List[Dict]:
        """Return all classical moves for a game."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM moves
                WHERE game_id = ?
                ORDER BY move_number
                """,
                (game_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_recent_games(self, limit: int = 10) -> List[Dict]:
        """Return recent completed classical games."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                SELECT * FROM games
                WHERE {self._COMPLETED_GAMES_WHERE}
                ORDER BY end_time DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_game_by_id(self, game_id: int) -> Optional[Dict]:
        """Return one classical game row by id."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM games WHERE id = ?", (game_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ QUANTUM MATCH PERSISTENCE ============

    def _ensure_agent(self, cursor: sqlite3.Cursor, agent: Any) -> int:
        """Upsert one agent identity and return its id."""
        name = getattr(agent, "name", "Unknown Agent")
        kind = getattr(agent, "kind", "bot")
        strategy_name = getattr(agent, "strategy_name", "") or ""
        version = getattr(agent, "version", "") or ""
        config_json = json.dumps(getattr(agent, "config_json", {}) or {}, sort_keys=True)

        cursor.execute(
            """
            SELECT id FROM agents
            WHERE name = ? AND kind = ? AND strategy_name = ? AND version = ?
            """,
            (name, kind, strategy_name, version),
        )
        row = cursor.fetchone()
        if row:
            cursor.execute(
                "UPDATE agents SET config_json = ? WHERE id = ?",
                (config_json, row["id"]),
            )
            return row["id"]

        cursor.execute(
            """
            INSERT INTO agents (name, kind, strategy_name, version, config_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (name, kind, strategy_name, version, config_json),
        )
        return cursor.lastrowid

    def record_quantum_match(self, result: Any) -> int:
        """Persist one completed or aborted quantum match and rebuild derived stats."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            white_agent_id = self._ensure_agent(cursor, result.white_agent)
            black_agent_id = self._ensure_agent(cursor, result.black_agent)
            end = datetime.now()
            start_time = (end - timedelta(seconds=int(result.duration_seconds))).isoformat()
            end_time = end.isoformat()

            cursor.execute(
                """
                INSERT INTO quantum_matches (
                    start_time, end_time, duration_seconds, seed, mode,
                    white_agent_id, black_agent_id, winner, result_type,
                    full_moves, total_plies, final_board_state, notes
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    start_time,
                    end_time,
                    int(result.duration_seconds),
                    int(result.seed),
                    result.mode,
                    white_agent_id,
                    black_agent_id,
                    result.winner.value if result.winner else None,
                    result.result_type,
                    int(result.full_moves),
                    int(result.total_plies),
                    json.dumps(result.final_board_state),
                    result.notes,
                ),
            )
            match_id = cursor.lastrowid

            for action_record in result.action_records:
                cursor.execute(
                    """
                    INSERT INTO quantum_match_actions (
                        match_id, ply_number, color, action_kind, piece_id,
                        source_squares, target_squares, notation, capture_succeeded,
                        promoted_piece_id, decision_time_ms, chosen_score,
                        events_json, board_state_json, timestamp
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        match_id,
                        action_record.ply_number,
                        action_record.color.value,
                        action_record.action.action_kind.value,
                        action_record.action.piece_id,
                        json.dumps(
                            [square.to_algebraic() for square in action_record.action.source_squares()]
                        ),
                        json.dumps(
                            [square.to_algebraic() for square in action_record.action.target_squares()]
                        ),
                        action_record.notation,
                        action_record.capture_succeeded,
                        action_record.promoted_piece_id,
                        float(action_record.decision_time_ms),
                        action_record.chosen_score,
                        json.dumps(action_record.events),
                        json.dumps(action_record.board_state),
                        datetime.now().isoformat(),
                    ),
                )

            for summary, agent_id in (
                (result.white_summary, white_agent_id),
                (result.black_summary, black_agent_id),
            ):
                cursor.execute(
                    """
                    INSERT INTO quantum_agent_match_stats (
                        match_id, agent_id, color, won, lost, drawn,
                        actions_total, regular_actions, split_actions, merge_actions,
                        capture_attempts, capture_successes, promotions,
                        average_legal_actions, average_live_branches,
                        average_expected_material, average_king_existence,
                        average_decision_time_ms, expected_material_swing,
                        king_probability_swing, full_moves
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        match_id,
                        agent_id,
                        summary.color.value,
                        int(summary.won),
                        int(summary.lost),
                        int(summary.drawn),
                        summary.actions_total,
                        summary.regular_actions,
                        summary.split_actions,
                        summary.merge_actions,
                        summary.capture_attempts,
                        summary.capture_successes,
                        summary.promotions,
                        summary.average_legal_actions,
                        summary.average_live_branches,
                        summary.average_expected_material,
                        summary.average_king_existence,
                        summary.average_decision_time_ms,
                        summary.expected_material_swing,
                        summary.king_probability_swing,
                        int(result.full_moves),
                    ),
                )

            self._rebuild_quantum_agent_stats_from_matches(cursor)

        return match_id

    def get_recent_quantum_matches(self, limit: int = 10, match_id: Optional[int] = None) -> List[Dict]:
        """Return recent quantum matches with both agents, aborted ones included, newest first.

        With `match_id`, return only that match.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    q.id, q.start_time, q.end_time, q.duration_seconds, q.mode,
                    q.winner, q.result_type, q.full_moves, q.total_plies,
                    q.white_agent_id, q.black_agent_id,
                    w.name AS white_name, w.version AS white_version,
                    b.name AS black_name, b.version AS black_version
                FROM quantum_matches q
                LEFT JOIN agents w ON w.id = q.white_agent_id
                LEFT JOIN agents b ON b.id = q.black_agent_id
                WHERE ? IS NULL OR q.id = ?
                ORDER BY q.end_time DESC, q.id DESC
                LIMIT ?
                """,
                (match_id, match_id, limit),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_quantum_match_by_id(self, match_id: int) -> Optional[Dict]:
        """Return one quantum match row."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM quantum_matches WHERE id = ?", (match_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            result = dict(row)
            result["final_board_state"] = json.loads(result["final_board_state"])
            return result

    def get_quantum_match_actions(self, match_id: int) -> List[Dict]:
        """Return persisted ply records for one quantum match; an unreadable JSON value is None."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM quantum_match_actions
                WHERE match_id = ?
                ORDER BY ply_number
                """,
                (match_id,),
            )
            rows = [dict(row) for row in cursor.fetchall()]
            for row in rows:
                for column in ("source_squares", "target_squares", "events_json", "board_state_json"):
                    try:
                        row[column] = json.loads(row[column])
                    except (ValueError, TypeError, RecursionError):
                        # One damaged value must not hide the rest of the match.
                        row[column] = None
            return rows

    def get_quantum_bot_stats(self, agent_name: Optional[str] = None) -> List[Dict]:
        """Return derived quantum stats for bots."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if agent_name:
                cursor.execute(
                    f"""
                    {self._SELECT_AGENT_STATS}
                    WHERE kind = 'bot' AND agent_name = ?
                    ORDER BY matches_won DESC, matches_played DESC, agent_name ASC
                    """,
                    (agent_name,),
                )
            else:
                cursor.execute(
                    f"""
                    {self._SELECT_AGENT_STATS}
                    WHERE kind = 'bot'
                    ORDER BY matches_won DESC, matches_played DESC, agent_name ASC
                    """
                )
            return [dict(row) for row in cursor.fetchall()]

    def get_quantum_bot_leaderboard(self, limit: int = 10) -> List[Dict]:
        """Return the top derived bot rows."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                {self._SELECT_AGENT_STATS}
                WHERE kind = 'bot' AND matches_played > 0
                ORDER BY matches_won DESC, matches_played DESC, agent_name ASC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ SAVED GAMES ============

    def save_game_state(
        self,
        name: str,
        board_state: Dict,
        current_turn: str,
        move_count: int,
        white_player: str = "Player 1",
        black_player: str = "Player 2",
        description: str = "",
    ):
        """Save the current classical game state for later loading."""
        board_json = json.dumps(board_state)

        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """
                    INSERT INTO saved_games
                    (name, description, board_state, current_turn, move_count,
                     white_player, black_player)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        description,
                        board_json,
                        current_turn,
                        move_count,
                        white_player,
                        black_player,
                    ),
                )
            except sqlite3.IntegrityError:
                cursor.execute(
                    """
                    UPDATE saved_games
                    SET board_state = ?, current_turn = ?, move_count = ?,
                        white_player = ?, black_player = ?, description = ?,
                        updated_at = ?
                    WHERE name = ?
                    """,
                    (
                        board_json,
                        current_turn,
                        move_count,
                        white_player,
                        black_player,
                        description,
                        datetime.now().isoformat(),
                        name,
                    ),
                )

    def load_game_state(self, name: str) -> Optional[Dict]:
        """Load a named saved classical game."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM saved_games WHERE name = ?", (name,))
            row = cursor.fetchone()
            if row is None:
                return None
            game_dict = dict(row)
            game_dict["board_state"] = json.loads(game_dict["board_state"])
            return game_dict

    def delete_saved_game(self, name: str):
        """Delete a named saved game."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM saved_games WHERE name = ?", (name,))

    def list_saved_games(self) -> List[Dict]:
        """Return saved classical game metadata without board payloads."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, name, description, current_turn, move_count,
                       white_player, black_player, created_at, updated_at
                FROM saved_games
                ORDER BY updated_at DESC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ CLASSICAL STATS ============

    def _update_player_stats(
        self, cursor: sqlite3.Cursor, player_name: str, won: bool, draw: bool, moves: int, duration: int
    ):
        """Update derived classical player statistics."""
        cursor.execute("SELECT * FROM player_stats WHERE player_name = ?", (player_name,))
        row = cursor.fetchone()

        if row:
            stats = dict(row)
            games_played = stats["games_played"] + 1
            games_won = stats["games_won"] + (1 if won else 0)
            games_lost = stats["games_lost"] + (1 if not won and not draw else 0)
            games_drawn = stats["games_drawn"] + (1 if draw else 0)
            total_moves = stats["total_moves"] + moves
            total_duration = stats["average_game_duration"] * stats["games_played"] + duration
            avg_duration = total_duration / games_played
            longest = max(stats["longest_game_moves"], moves)
            shortest = (
                min(stats["shortest_game_moves"], moves)
                if stats["shortest_game_moves"] > 0
                else moves
            )

            cursor.execute(
                """
                UPDATE player_stats
                SET games_played = ?, games_won = ?, games_lost = ?, games_drawn = ?,
                    total_moves = ?, average_game_duration = ?,
                    longest_game_moves = ?, shortest_game_moves = ?,
                    last_played = ?, updated_at = ?
                WHERE player_name = ?
                """,
                (
                    games_played,
                    games_won,
                    games_lost,
                    games_drawn,
                    total_moves,
                    avg_duration,
                    longest,
                    shortest,
                    datetime.now().isoformat(),
                    datetime.now().isoformat(),
                    player_name,
                ),
            )
        else:
            cursor.execute(
                """
                INSERT INTO player_stats
                (player_name, games_played, games_won, games_lost, games_drawn,
                 total_moves, average_game_duration, longest_game_moves,
                 shortest_game_moves, last_played)
                VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    player_name,
                    1 if won else 0,
                    1 if not won and not draw else 0,
                    1 if draw else 0,
                    moves,
                    duration,
                    moves,
                    moves,
                    datetime.now().isoformat(),
                ),
            )

    def get_player_stats(self, player_name: str) -> Optional[Dict]:
        """Return one classical player stats row."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM player_stats WHERE player_name = ?", (player_name,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_all_players_stats(self) -> List[Dict]:
        """Return all classical player stats rows."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM player_stats
                ORDER BY games_won DESC, games_played DESC
                """
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_leaderboard(self, limit: int = 10) -> List[Dict]:
        """Return classical player leaderboard rows."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM player_stats
                WHERE games_played > 0
                ORDER BY games_won DESC, games_played DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ UTILITY METHODS ============

    def clear_all_data(self):
        """Delete all tracked classical and quantum records."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM quantum_match_actions")
            cursor.execute("DELETE FROM quantum_agent_match_stats")
            cursor.execute("DELETE FROM quantum_matches")
            cursor.execute("DELETE FROM quantum_agent_stats")
            cursor.execute("DELETE FROM agents")
            cursor.execute("DELETE FROM moves")
            cursor.execute("DELETE FROM games")
            cursor.execute("DELETE FROM saved_games")
            cursor.execute("DELETE FROM player_stats")

    def get_database_stats(self) -> Dict:
        """Return a high-level database summary."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM games
                WHERE {self._COMPLETED_GAMES_WHERE}
                """
            )
            completed_games = cursor.fetchone()["count"]

            cursor.execute("SELECT COUNT(*) AS count FROM saved_games")
            saved_games = cursor.fetchone()["count"]

            cursor.execute("SELECT COUNT(*) AS count FROM player_stats")
            players = cursor.fetchone()["count"]

            cursor.execute("SELECT COUNT(*) AS count FROM moves")
            total_moves = cursor.fetchone()["count"]

            cursor.execute(
                f"""
                SELECT COUNT(*) AS count
                FROM quantum_matches
                WHERE {self._COMPLETED_QUANTUM_MATCHES_WHERE}
                """
            )
            quantum_matches = cursor.fetchone()["count"]

            cursor.execute("SELECT COUNT(*) AS count FROM quantum_agent_stats WHERE kind = 'bot'")
            quantum_bots = cursor.fetchone()["count"]

            return {
                "completed_games": completed_games,
                "saved_games": saved_games,
                "players": players,
                "total_moves": total_moves,
                "quantum_matches": quantum_matches,
                "quantum_bots": quantum_bots,
            }


_database: Optional[GameDatabase] = None


def get_database() -> GameDatabase:
    """Return the process-wide database singleton."""
    global _database
    if _database is None:
        _database = GameDatabase()
    return _database
