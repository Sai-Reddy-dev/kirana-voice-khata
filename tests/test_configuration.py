from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
import pytest

from backend import config, database, extractor, main, routes, stt, tts


def test_env_example_exists_and_dotenv_is_ignored() -> None:
    root = config.PROJECT_ROOT
    env_example = root / ".env.example"
    gitignore = root / ".gitignore"

    assert env_example.is_file()
    example_text = env_example.read_text(encoding="utf-8")
    for var_name in (
        "PORT",
        "DATABASE_PATH",
        "PRISMA_API_KEY",
        "PRISMA_BASE_URL",
        "TIMBRE_API_KEY",
        "TIMBRE_BASE_URL",
        "GEMINI_API_KEY",
    ):
        assert f"{var_name}=" in example_text

    gitignore_lines = {line.strip() for line in gitignore.read_text(encoding="utf-8").splitlines()}
    assert ".env" in gitignore_lines
    assert "!.env.example" in gitignore_lines

    tracked_env = subprocess.run(
        ["git", "ls-files", ".env"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    assert tracked_env.stdout.strip() == ""


def test_docker_foundation_files_expose_port_and_serve_built_frontend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = config.PROJECT_ROOT
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    dockerignore = (root / ".dockerignore").read_text(encoding="utf-8")

    assert "npm run build" in dockerfile
    assert "COPY --from=frontend-build /app/frontend/dist ./frontend/dist" in dockerfile
    assert "EXPOSE 10000" in dockerfile
    assert "uvicorn backend.main:app" in dockerfile
    assert "${PORT:-10000}:${PORT:-10000}" in compose
    assert "DATABASE_PATH: \"/var/data/kirana.db\"" in compose
    assert "frontend/dist" in dockerignore
    assert ".env" in dockerignore

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "spa.db")
    dist_index = config.DEFAULT_FRONTEND_DIST_DIR / "index.html"
    assert dist_index.is_file()
    with TestClient(main.app) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "Kirana Voice Khata" in root_resp.text


def test_safe_env_reading_and_feature_status_masking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("PRISMA_API_KEY", "   ")
    monkeypatch.setenv("TIMBRE_API_KEY", " secret-timbre-value ")

    assert config.get_optional_env("GEMINI_API_KEY") is None
    assert config.get_optional_env("GEMINI_API_KEY", "fallback") == "fallback"
    assert config.get_optional_env("PRISMA_API_KEY") is None
    assert config.get_optional_env("TIMBRE_API_KEY") == "secret-timbre-value"

    status = config.get_feature_configuration_status()
    assert status == {"gemini": False, "stt": False, "tts": True}


def test_app_starts_without_external_ai_keys_and_serves_core_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "nokeys.db")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("PRISMA_API_KEY", raising=False)
    monkeypatch.delenv("TIMBRE_API_KEY", raising=False)
    monkeypatch.setattr(extractor, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(stt, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(tts, "load_dotenv", lambda **kwargs: None)

    with TestClient(main.app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/health/db").status_code == 200
        assert client.post("/api/customers", json={"name": "Asha"}).status_code == 201
        assert client.get("/api/customers").status_code == 200
        assert client.get("/api/summary/today").status_code == 200
        assert client.get("/api/reminders").status_code == 200


def test_missing_ai_keys_return_clear_configuration_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "missingkeys.db")
    monkeypatch.setattr(routes, "VOICE_LOG_PATH", tmp_path / "voice.jsonl")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("PRISMA_API_KEY", raising=False)
    monkeypatch.delenv("TIMBRE_API_KEY", raising=False)
    monkeypatch.setattr(extractor, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(stt, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(tts, "load_dotenv", lambda **kwargs: None)

    with TestClient(main.app) as client:
        text_resp = client.post("/api/text", json={"text": "రాము 500 అప్పు"})
        assert text_resp.status_code == 503
        assert text_resp.json()["detail"]["error"] == "gemini_not_configured"
        assert "GEMINI_API_KEY" in text_resp.json()["detail"]["message"]

        voice_no_stt = client.post(
            "/api/voice",
            files={"audio_file": ("clip.wav", b"RIFF0000WAVE", "audio/wav")},
            data={"language": "te-IN"},
        )
        assert voice_no_stt.status_code == 503
        assert voice_no_stt.json()["result"]["error"] == "stt_not_configured"

        # With STT returning speech, missing GEMINI_API_KEY reports gemini_not_configured cleanly.
        monkeypatch.setattr(stt, "transcribe", lambda *args, **kwargs: "రాము 500 అప్పు")
        voice_no_gemini = client.post(
            "/api/voice",
            files={"audio_file": ("clip.wav", b"RIFF0000WAVE", "audio/wav")},
            data={"language": "te-IN"},
        )
        assert voice_no_gemini.status_code == 503
        assert voice_no_gemini.json()["result"]["error"] == "gemini_not_configured"
        assert "GEMINI_API_KEY" in voice_no_gemini.json()["result"]["message"]


def test_invalid_configuration_fails_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # DATABASE_PATH pointing at an existing directory cannot be opened as a SQLite file.
    directory_path = tmp_path / "dir_not_file"
    directory_path.mkdir()
    monkeypatch.setenv("DATABASE_PATH", str(directory_path))
    with pytest.raises(database.DatabaseConnectionError):
        database.init_db()

    # Whitespace-only external URL/keys fall back safely or fail cleanly without crashes.
    monkeypatch.setenv("PRISMA_BASE_URL", "   ")
    monkeypatch.setenv("PRISMA_API_KEY", "   ")
    monkeypatch.setattr(stt, "load_dotenv", lambda **kwargs: None)
    with pytest.raises(stt.STTConfigurationError):
        stt.transcribe(b"RIFF0000WAVE", "audio/wav")
