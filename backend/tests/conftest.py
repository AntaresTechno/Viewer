"""Tests wire the same explicit host port as the application bootstrap."""

import pytest

from app.services.legado_browser_host import configure_legado_host


@pytest.fixture(autouse=True)
def legado_host():
    configure_legado_host()
