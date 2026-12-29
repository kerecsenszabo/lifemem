"""Locations and filesystem setup for Lifemem."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

ENV_HOME = "LIFEMEM_HOME"
DIR_MODE = 0o700
FILE_MODE = 0o600
DB_NAME = "lifemem.db"
PROFILE_NAME = "profile.md"
DOCUMENTS_NAME = "documents"


def data_home(home: str | os.PathLike[str] | None = None) -> Path:
    """Return the Lifemem data directory (explicit > LIFEMEM_HOME > ~/.lifemem)."""
    if home is not None:
        return Path(home).expanduser()
    env = os.environ.get(ENV_HOME)
    if env:
        return Path(env).expanduser()
    return Path.home() / ".lifemem"


def db_path(home: Path) -> Path:
    return home / DB_NAME


def profile_path(home: Path) -> Path:
    return home / PROFILE_NAME


def documents_path(home: Path) -> Path:
    return home / DOCUMENTS_NAME


def ensure_documents_dir(home: Path) -> Path:
    path = documents_path(home)
    ensure_home(home)
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        path.chmod(DIR_MODE)
    return path


def ensure_home(home: Path) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        home.chmod(DIR_MODE)
    return home


def harden_file(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.chmod(FILE_MODE)


def app_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("lifemem")
    except PackageNotFoundError:
        from lifemem import __version__

        return __version__
