"""Path resolution for durable per-user state outside the repository."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def default_home_dir() -> Path:
    """Return durable per-user data directory outside any git checkout."""
    env_home = os.environ.get("SWE_MILESTONE_AF_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return (Path(xdg).expanduser() / "swe-milestone-af").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "swe-milestone-af").resolve()
    return (Path.home() / ".local" / "share" / "swe-milestone-af").resolve()


def resolve_paths(home: str | Path | None = None, db_path: str | Path | None = None) -> tuple[Path, Path, Path]:
    """Return (home_dir, db_file, artifacts_dir), ensuring directories exist."""
    base = Path(home).expanduser().resolve() if home else default_home_dir()
    db_file = Path(db_path).expanduser().resolve() if db_path else (base / "ledger.sqlite3")
    artifacts_dir = db_file.parent / "artifacts"
    base.mkdir(parents=True, exist_ok=True)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    return base, db_file, artifacts_dir
