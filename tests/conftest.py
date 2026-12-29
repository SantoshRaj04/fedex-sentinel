import pytest

from sentinel import llm


@pytest.fixture(autouse=True)
def _isolate_tests(monkeypatch, tmp_path):
    """Keep tests deterministic and redirect run metadata away from config/run_config.json."""
    monkeypatch.setattr(llm, "_get_api_key", lambda: None)
    monkeypatch.setattr(llm, "load_dotenv", lambda **kwargs: False)
    monkeypatch.setattr(llm, "RUN_CONFIG_PATH", tmp_path / "run_config.json")
