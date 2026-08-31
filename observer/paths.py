"""Where the observer looks for data, and where it keeps its own cache.

The cache deliberately lives under %LOCALAPPDATA% rather than next to the
project: the project directory may sit on a redirected network drive, and a
SQLite file on an SMB share is both slow and prone to locking errors.
"""
from __future__ import annotations

import os
from pathlib import Path

from .version import APP_SLUG


def home() -> Path:
    return Path(os.path.expanduser("~"))


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (home() / ".claude"))


def claude_projects_dir() -> Path:
    return claude_home() / "projects"


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (home() / ".codex"))


def cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(home() / ".cache")
    d = Path(base) / APP_SLUG
    d.mkdir(parents=True, exist_ok=True)
    return d


def index_db_path() -> Path:
    return cache_dir() / "index.db"


def decode_project_slug(slug: str) -> str:
    r"""Turn a Claude Code project directory name back into a rough path.

    ``C--work-my-project`` -> ``C:\work\my\project``. The encoding
    is lossy -- ``\``, ``-`` and ``_`` in the original path all collapse to a
    single ``-`` -- so this is a display fallback only, used when no transcript
    entry in a session has supplied a real ``cwd``.
    """
    s = slug
    if len(s) > 3 and s[1:3] == "--":
        return s[0] + ":\\" + s[3:].replace("-", "\\")
    return s.replace("-", "\\")
