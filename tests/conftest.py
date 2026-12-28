import pytest

from sentinel import llm


@pytest.fixture(autouse=True)
def _disable_live_gemini_in_tests(monkeypatch):
    """Keep the test suite deterministic and avoid live API calls even if .env is present."""
    monkeypatch.setattr(llm, "_get_api_key", lambda: None)
    monkeypatch.setattr(llm, "load_dotenv", lambda **kwargs: False)
