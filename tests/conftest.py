import pytest


@pytest.fixture(autouse=True)
def isolate_deployment_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in (
        "DATABASE_PATH",
        "RENDER",
    ):
        monkeypatch.delenv(variable, raising=False)
