"""Shared fixtures: every test is sandboxed in its own LIFEMEM_HOME and HOME."""

from __future__ import annotations

import pytest

from lifemem.memory import Memory


@pytest.fixture
def sandbox_home(tmp_path, monkeypatch):
    """A fake HOME so client detection/connect never touches the real one."""
    path = tmp_path / "user-home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def home(tmp_path, monkeypatch, sandbox_home):
    path = tmp_path / "lifemem-home"
    monkeypatch.setenv("LIFEMEM_HOME", str(path))
    return path


@pytest.fixture
def memory(home):
    with Memory(home) as store:
        yield store
