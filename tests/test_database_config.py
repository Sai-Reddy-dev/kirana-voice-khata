from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from backend import database, main


def _database_filename() -> str:
    with closing(database.get_connection()) as connection:
        return connection.execute("PRAGMA database_list").fetchone()[2]


def test_database_path_defaults_to_existing_local_path() -> None:
    expected = Path(__file__).resolve().parent.parent / "data" / "kirana.db"

    assert database.DEFAULT_DATABASE_PATH == expected


def test_unconfigured_database_uses_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default_path = tmp_path / "local" / "kirana.db"
    monkeypatch.setattr(database, "DATABASE_PATH", default_path)
    monkeypatch.delenv("DATABASE_PATH", raising=False)

    database.init_db()

    assert Path(_database_filename()) == default_path


def test_configured_database_path_is_created_and_initialized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured_path = tmp_path / "persistent" / "kirana.db"
    monkeypatch.setenv("DATABASE_PATH", str(configured_path))

    database.init_db()

    assert configured_path.is_file()
    assert Path(_database_filename()) == configured_path
    with closing(database.get_connection()) as connection:
        table_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {"customers", "transactions", "pending_entries"} <= table_names


def test_database_initialization_preserves_existing_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured_path = tmp_path / "persistent" / "kirana.db"
    monkeypatch.setenv("DATABASE_PATH", str(configured_path))
    database.init_db()
    with closing(database.get_connection()) as connection, connection:
        connection.execute(
            "INSERT INTO customers (name, normalized_name) VALUES (?, ?)",
            ("Fictional Customer", "fictional customer"),
        )

    database.init_db()

    with closing(database.get_connection()) as connection:
        assert connection.execute(
            "SELECT name FROM customers"
        ).fetchone()[0] == "Fictional Customer"


def test_db_session_commits_rolls_back_and_closes_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "session.db")
    database.init_db()

    with database.db_session(immediate=True) as conn:
        conn.execute(
            "INSERT INTO customers (name, normalized_name) VALUES (?, ?)",
            ("Asha", "asha"),
        )

    with pytest.raises(RuntimeError, match="boom"):
        with database.db_session(immediate=True) as conn:
            conn.execute(
                "INSERT INTO customers (name, normalized_name) VALUES (?, ?)",
                ("ShouldRollback", "shouldrollback"),
            )
            raise RuntimeError("boom")

    with database.db_session(write=False) as conn:
        names = [
            row[0]
            for row in conn.execute("SELECT name FROM customers ORDER BY id").fetchall()
        ]
    assert names == ["Asha"]

    # FastAPI dependency generator closes cleanly.
    gen = database.get_db()
    dep_conn = next(gen)
    assert dep_conn.execute("SELECT 1").fetchone() == (1,)
    with pytest.raises(StopIteration):
        next(gen)
    with pytest.raises(sqlite3.ProgrammingError):
        dep_conn.execute("SELECT 1")


def test_database_connection_failures_raise_sanitized_error_and_503(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Uncreatable parent directory (parent path is an existing file).
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    monkeypatch.setenv("DATABASE_PATH", str(blocker / "kirana.db"))

    with pytest.raises(database.DatabaseConnectionError, match="unavailable"):
        database.get_connection()

    health_down = database.check_database_health()
    assert health_down["connected"] is False
    assert health_down["error"] == "database_unavailable"

    # Startup fails fast with DatabaseConnectionError when database directory is unusable.
    with pytest.raises(database.DatabaseConnectionError, match="unavailable"):
        database.init_db()

    # Runtime connection failures after app startup return sanitized 503 responses.
    good_path = tmp_path / "healthy.db"
    monkeypatch.setenv("DATABASE_PATH", str(good_path))
    with TestClient(main.app, raise_server_exceptions=False) as client:
        ok_resp = client.get("/health/db")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["connected"] is True
        assert ok_resp.json()["schema_version"] == 1
        assert ok_resp.json()["foreign_keys"] is True

        monkeypatch.setenv("DATABASE_PATH", str(blocker / "kirana.db"))
        db_health_resp = client.get("/health/db")
        assert db_health_resp.status_code == 503
        assert db_health_resp.json()["connected"] is False

        api_resp = client.get("/api/customers")
        assert api_resp.status_code == 503
        assert api_resp.json()["status"] == "database_unavailable"
        assert str(blocker) not in api_resp.text

    # Corrupt non-SQLite database file closes connection cleanly and raises DatabaseConnectionError.
    corrupt_path = tmp_path / "corrupt.db"
    corrupt_path.write_bytes(b"definitely not a sqlite database header")
    monkeypatch.setenv("DATABASE_PATH", str(corrupt_path))
    with pytest.raises(database.DatabaseConnectionError):
        database.get_connection()
