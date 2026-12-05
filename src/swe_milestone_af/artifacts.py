"""Content-addressed local artifact store with integrity verification."""
from __future__ import annotations

import io
import json
import os
import tarfile
from pathlib import Path
from typing import Any

from .hashing import sha256_bytes, sha256_file

DEFAULT_EXCLUDES = {".git", "__pycache__", ".DS_Store", ".pytest_cache", "target", "build", "dist", "node_modules"}


class ArtifactStore:
    """Stores immutable blobs and deterministic directory bundles by SHA-256."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _relpath(self, digest: str, ext: str) -> str:
        return f"sha256/{digest[:2]}/{digest}.{ext}"

    def path_for(self, relpath: str) -> Path:
        return self.root / relpath

    def put_bytes(self, data: bytes, ext: str = "bin") -> tuple[str, int, str]:
        digest = sha256_bytes(data)
        rel = self._relpath(digest, ext)
        target = self.path_for(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            tmp = target.with_suffix(target.suffix + f".tmp.{os.getpid()}")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        return digest, len(data), rel

    def put_json(self, obj: Any) -> tuple[str, int, str]:
        raw = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True).encode("utf-8")
        return self.put_bytes(raw, ext="json")

    def put_text(self, text: str) -> tuple[str, int, str]:
        return self.put_bytes(text.encode("utf-8"), ext="txt")

    def put_directory(self, src_dir: Path, excludes: set[str] | None = None) -> tuple[str, int, str]:
        """Pack a directory into a deterministic tar.gz (zeroed mtime/uid/gid) and store it."""
        excl = excludes if excludes is not None else DEFAULT_EXCLUDES
        src_dir = src_dir.resolve()
        buf = io.BytesIO()
        files: list[Path] = []
        for p in src_dir.rglob("*"):
            rel_parts = p.relative_to(src_dir).parts
            if any(part in excl for part in rel_parts):
                continue
            if p.is_file():
                files.append(p)
        files.sort(key=lambda p: p.relative_to(src_dir).as_posix())

        with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6, format=tarfile.PAX_FORMAT) as tf:
            for fpath in files:
                rel = fpath.relative_to(src_dir).as_posix()
                data = fpath.read_bytes()
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                info.mtime = 0
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                info.mode = 0o755 if os.access(fpath, os.X_OK) else 0o644
                tf.addfile(info, io.BytesIO(data))

        return self.put_bytes(buf.getvalue(), ext="tar.gz")

    def extract_directory(self, relpath: str, dest_dir: Path) -> None:
        """Safely extract a stored tar.gz bundle into dest_dir."""
        archive = self.path_for(relpath)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest_dir.resolve()
        with tarfile.open(archive, mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                target = (dest_resolved / member.name).resolve()
                if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                    raise ValueError(f"Unsafe path in archive: {member.name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    target.write_bytes(src.read())
                    os.chmod(target, member.mode & 0o777)

    def read_bytes(self, relpath: str) -> bytes:
        return self.path_for(relpath).read_bytes()

    def verify(self, digest: str, relpath: str) -> bool:
        p = self.path_for(relpath)
        if not p.exists():
            return False
        return sha256_file(p) == digest
