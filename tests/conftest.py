"""Pytest configuration and fixtures for the Chasing Dory SDK test suite."""

import socket

import pytest


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Forbid real network creation in all tests; individual mocks remain usable."""

    def forbidden(*args, **kwargs):
        raise AssertionError("network disabled for offline regression tests")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


def pytest_collection_modifyitems(config, items):
    """Add markers to tests based on their location."""
    for item in items:
        # Mark integration tests (tests that would communicate with hardware)
        if "integration" in str(item.fspath):
            item.add_marker(pytest.mark.integration)
        # Mark hardware tests (require physical ROV)
        if "hardware" in str(item.fspath):
            item.add_marker(pytest.mark.hardware)
