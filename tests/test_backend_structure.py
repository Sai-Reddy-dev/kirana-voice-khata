from pathlib import Path

from backend import (
    audio,
    config,
    database,
    errors,
    extractor,
    ledger,
    main,
    models,
    money,
    numbers,
    orders,
    pipeline,
    reminders,
    resolver,
    routes,
    stt,
    tts,
)


def test_backend_logical_modules_and_reexports_are_consistent(tmp_path: Path, monkeypatch) -> None:
    # Configuration module resolves fallback vs env DATABASE_PATH cleanly.
    fallback = tmp_path / "fallback.db"
    monkeypatch.delenv("DATABASE_PATH", raising=False)
    assert config.get_database_path(fallback) == fallback

    env_path = tmp_path / "env.db"
    monkeypatch.setenv("DATABASE_PATH", str(env_path))
    assert config.get_database_path(fallback) == env_path

    # Domain errors remain backward-compatible with ValueError / RuntimeError re-exports.
    assert database.DatabaseConnectionError is errors.DatabaseConnectionError
    assert ledger.ArchivedCustomerError is errors.ArchivedCustomerError
    assert ledger.SimilarCustomerConflict is errors.SimilarCustomerConflict
    assert orders.OrderConflictError is errors.OrderConflictError

    assert issubclass(errors.ArchivedCustomerError, (ValueError, errors.KiranaError))
    assert issubclass(errors.SimilarCustomerConflict, (ValueError, errors.KiranaError))
    assert issubclass(errors.OrderConflictError, (ValueError, errors.KiranaError))
    assert issubclass(errors.DatabaseConnectionError, errors.KiranaError)

    # Key architectural modules expose their public entrypoints.
    assert callable(main.app)
    assert routes.router.prefix == "/api"
    assert hasattr(models, "TransactionExtraction")
    assert hasattr(models, "OrderCreate")
    assert hasattr(models, "PurchaseReminderCreate")
    assert hasattr(money, "rupees_to_paise")
    assert hasattr(numbers, "parse_telugu_number")
    assert hasattr(resolver, "resolve_customer")
    assert hasattr(pipeline, "handle_text")
    assert hasattr(reminders, "create_reminder")
    assert hasattr(stt, "transcribe")
    assert hasattr(tts, "speak")
    assert hasattr(extractor, "extract_transaction")
    assert hasattr(audio, "prepare_audio")
