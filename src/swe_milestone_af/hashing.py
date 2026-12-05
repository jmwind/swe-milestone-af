"""Canonical JSON serialization and SHA-256 hashing utilities."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def canonical_json(obj: Any) -> str:
    """Deterministic JSON encoding for stable content digests."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_json(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_directory(root: Path, exclude_names: set[str] | None = None) -> str:
    """Compute a deterministic digest of all files under root."""
    exclude = exclude_names or {".git", "__pycache__", ".DS_Store", ".pytest_cache", "node_modules"}
    h = hashlib.sha256()
    root = root.resolve()
    files: list[Path] = []
    for p in root.rglob("*"):
        rel_parts = p.relative_to(root).parts
        if any(part in exclude for part in rel_parts):
            continue
        if p.is_file():
            files.append(p)
    files.sort(key=lambda p: p.relative_to(root).as_posix())
    for fpath in files:
        rel = fpath.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(sha256_file(fpath).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def short_id(prefix: str, payload: Any, length: int = 12) -> str:
    digest = sha256_json(payload)
    return f"{prefix}_{digest[:length]}"
