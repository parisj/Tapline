from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _keep_the_test_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without this, a test that stops an application would end pytest 28 seconds later."""
    monkeypatch.setattr("src.app.signals._give_up", lambda: None)
