import pytest


@pytest.fixture(autouse=True)
def _commercial_edition(monkeypatch):
    # Content safety is commercial-only; tests here describe commercial behaviour unless they opt out.
    monkeypatch.setenv("BISHENG_PRO", "true")
