"""Keep the application's database singleton isolated during every pytest test."""

import pytest

from backend import database


@pytest.fixture(autouse=True)
def isolated_database_singleton(tmp_path, monkeypatch):
    # ChessEngine(track_in_db=True) requests this singleton before some test
    # helpers replace engine.db with their own database.
    monkeypatch.setattr(database, "_database", database.GameDatabase(tmp_path / "quantum_chess.db"))
