from datetime import timedelta
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PROMPTS_DIR = PROJECT_ROOT / "prompts"

DEFAULT_DATABASE_PATH = DATA_DIR / "kirana.db"
DEFAULT_VOICE_LOG_PATH = DATA_DIR / "voice_requests.jsonl"
DEFAULT_FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"
EXTRACT_SYSTEM_PROMPT_PATH = PROMPTS_DIR / "extract_system.txt"
EXTRACT_COMMAND_PROMPT_PATH = PROMPTS_DIR / "extract_command_system.txt"
DOTENV_PATH = PROJECT_ROOT / ".env"

SCHEMA_VERSION = 1
SQLITE_CONNECT_TIMEOUT_SECONDS = 15.0
SQLITE_BUSY_TIMEOUT_MS = 10000
MAX_AUDIO_BYTES = 15 * 1024 * 1024
PENDING_ENTRY_TTL = timedelta(minutes=5)

GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_FALLBACK_MODEL = "gemini-3.5-flash-lite"
DEFAULT_PRISMA_BASE_URL = "https://api.vachana.ai/stt/v3"
DEFAULT_TIMBRE_BASE_URL = "https://api.vachana.ai/api/v1/tts/inference"


def get_optional_env(name: str, default: str | None = None) -> str | None:
    """Safely read an environment variable, treating blank strings as unset."""
    raw = os.getenv(name)
    if raw is None:
        return default
    stripped = raw.strip()
    return stripped if stripped else default


def get_database_path(fallback: Path | None = None) -> Path:
    """Resolve active SQLite database path from DATABASE_PATH env or fallback."""
    configured = get_optional_env("DATABASE_PATH")
    if configured:
        return Path(configured)
    return fallback if fallback is not None else DEFAULT_DATABASE_PATH


def get_feature_configuration_status() -> dict[str, bool]:
    """Report which optional external AI keys are configured without revealing values."""
    return {
        "gemini": get_optional_env("GEMINI_API_KEY") is not None,
        "stt": get_optional_env("PRISMA_API_KEY") is not None,
        "tts": get_optional_env("TIMBRE_API_KEY") is not None,
    }
