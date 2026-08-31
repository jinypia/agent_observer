"""Single source of truth for the app's identity and version.

Everything that needs a version reads it from here: the window title, the
PyInstaller bundle, the Windows file metadata and the installer. ``build.ps1``
asserts that ``packaging/version_info.txt`` agrees with this file rather than
letting the two drift and shipping an installer whose version disagrees with the
app it installs.

Versioning is ``MAJOR.MINOR.PATCH``; Windows file metadata appends a fourth
component, so this must stay three-part.
"""
from __future__ import annotations

__version__ = "1.0.0"

APP_NAME = "Agent Observer"
APP_SLUG = "agent_observer"          # cache dir, config dir, instance key
EXE_NAME = "AgentObserver"
PUBLISHER = "jinypia"
HOMEPAGE = "https://github.com/jinypia/agent_observer"

# Stable across releases -- Inno Setup uses it to recognise an existing
# install and upgrade in place instead of stacking a second copy.
APP_ID = "640C4735-3183-4D74-9062-11D9241EB4F9"


def version_tuple() -> tuple[int, int, int]:
    return tuple(int(part) for part in __version__.split("."))  # type: ignore[return-value]


def file_version() -> str:
    """Four-part version string for Windows resources."""
    return f"{__version__}.0"
