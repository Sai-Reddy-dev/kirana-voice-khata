from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import config, database, extractor, main, stt, tts


def test_health_and_readiness_endpoints_report_startup_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ready.db")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("PRISMA_API_KEY", raising=False)
    monkeypatch.delenv("TIMBRE_API_KEY", raising=False)
    monkeypatch.setattr(extractor, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(stt, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(tts, "load_dotenv", lambda **kwargs: None)

    with TestClient(main.app) as client:
        assert client.get("/health").json() == {"status": "ok"}

        db_resp = client.get("/health/db")
        assert db_resp.status_code == 200
        assert db_resp.json()["connected"] is True
        assert db_resp.json()["schema_version"] == 1

        ready_resp = client.get("/health/ready")
        assert ready_resp.status_code == 200
        ready_data = ready_resp.json()
        assert ready_data["status"] == "ready"
        assert ready_data["ready"] is True
        assert ready_data["checks"]["prompt_template"] is True
        assert ready_data["optional_integrations"] == {
            "gemini": False,
            "stt": False,
            "tts": False,
        }
        assert main.app.state.startup_status["ready"] is True


def test_readiness_fails_503_when_prompt_missing_or_database_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ready_fail.db")
    with TestClient(main.app, raise_server_exceptions=False) as client:
        monkeypatch.setattr(
            config, "EXTRACT_SYSTEM_PROMPT_PATH", tmp_path / "missing_prompt.txt"
        )
        missing_prompt_resp = client.get("/health/ready")
        assert missing_prompt_resp.status_code == 503
        assert missing_prompt_resp.json()["status"] == "not_ready"
        assert missing_prompt_resp.json()["checks"]["prompt_template"] is False

        blocker = tmp_path / "file_not_dir"
        blocker.write_text("x", encoding="utf-8")
        monkeypatch.setenv("DATABASE_PATH", str(blocker / "kirana.db"))
        db_down_resp = client.get("/health/ready")
        assert db_down_resp.status_code == 503
        assert db_down_resp.json()["database"]["connected"] is False


def test_clear_backend_error_responses_never_leak_tracebacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "errors.db")

    def boom(*_args, **_kwargs):
        raise AssertionError("secret internal state value")

    with TestClient(main.app, raise_server_exceptions=False) as client:
        not_found = client.get("/api/orders/999")
        assert not_found.status_code == 404
        assert "Unknown order ID" in not_found.json()["detail"]

        validation_err = client.post("/api/customers", json={"name": "   "})
        assert validation_err.status_code == 422
        assert isinstance(validation_err.json()["detail"], list)

        monkeypatch.setattr("backend.ledger.list_customers", boom)
        internal_err = client.get("/api/customers")
        assert internal_err.status_code == 500
        assert internal_err.json() == {
            "status": "internal_error",
            "detail": "An unexpected internal error occurred.",
        }
        assert "secret internal state value" not in internal_err.text
        assert "Traceback" not in internal_err.text
