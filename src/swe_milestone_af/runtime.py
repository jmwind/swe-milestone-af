"""Docker-free runtime backends: zero-dependency bare-metal/sandbox runner and Gondolin adapter."""
from __future__ import annotations

import os
import platform
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .hashing import sha256_json


@dataclass
class WorkerHandle:
    backend: str
    workspace_dir: Path
    scratch_dir: Path
    cold_setup_seconds: float
    warm_startup_seconds: float


@dataclass
class CommandOutcome:
    returncode: int
    stdout: str
    stderr: str
    wall_seconds: float
    timed_out: bool
    peak_memory_mb: float | None
    disk_footprint_mb: float


def host_target_platform() -> str:
    sys_name = platform.system().lower()
    arch = platform.machine().lower()
    if arch in ("arm64", "aarch64"):
        arch = "arm64"
    elif arch in ("x86_64", "amd64"):
        arch = "x86_64"
    return f"{sys_name}-{arch}"


def _dir_size_mb(path: Path) -> float:
    total = 0
    if path.exists():
        for p in path.rglob("*"):
            if p.is_file():
                try:
                    total += p.stat().st_size
                except OSError:
                    pass
    return round(total / (1024.0 * 1024.0), 4)


class BareMetalRuntime:
    """Zero-dependency isolated workspace runner that works on bare metal or inside a sandbox."""

    name = "bare-metal"

    def image_digest(self) -> str:
        return sha256_json(
            {
                "backend": self.name,
                "platform": host_target_platform(),
                "python": sys.version.split()[0],
            }
        )

    def check(self) -> dict[str, Any]:
        return {
            "backend": self.name,
            "available": True,
            "verified": True,
            "isolation": "scrubbed-process-tempdir",
            "docker_required": False,
            "detail": f"Ready on {host_target_platform()} (Python {sys.version.split()[0]})",
        }

    def start_worker(self, label: str = "worker") -> WorkerHandle:
        t0 = time.perf_counter()
        root = Path(tempfile.mkdtemp(prefix=f"swe-af-{label}-"))
        workspace = root / "workspace"
        scratch = root / "readonly"
        workspace.mkdir(parents=True, exist_ok=True)
        scratch.mkdir(parents=True, exist_ok=True)
        elapsed = time.perf_counter() - t0
        return WorkerHandle(
            backend=self.name,
            workspace_dir=workspace,
            scratch_dir=scratch,
            cold_setup_seconds=0.0,
            warm_startup_seconds=round(elapsed, 6),
        )

    def run_bounded(
        self,
        handle: WorkerHandle,
        cmd: list[str],
        timeout_seconds: float,
        extra_env: dict[str, str] | None = None,
        stdin_text: str | None = None,
    ) -> CommandOutcome:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(handle.workspace_dir),
            "TMPDIR": str(handle.scratch_dir),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if extra_env:
            env.update(extra_env)

        t0 = time.perf_counter()
        timed_out = False
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_text,
                capture_output=True,
                text=True,
                cwd=str(handle.workspace_dir),
                env=env,
                timeout=timeout_seconds,
            )
            rc, out, err = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = 124
            out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        wall = time.perf_counter() - t0

        # Peak child RSS (macOS reports bytes, Linux reports KiB)
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        peak_mb = ru.ru_maxrss / (1024.0 * 1024.0) if sys.platform == "darwin" else ru.ru_maxrss / 1024.0
        return CommandOutcome(
            returncode=rc,
            stdout=out,
            stderr=err,
            wall_seconds=round(wall, 4),
            timed_out=timed_out,
            peak_memory_mb=round(peak_mb, 2),
            disk_footprint_mb=_dir_size_mb(handle.workspace_dir),
        )

    def destroy(self, handle: WorkerHandle) -> None:
        parent = handle.workspace_dir.parent
        if parent.exists() and parent.name.startswith("swe-af-"):
            shutil.rmtree(parent, ignore_errors=True)


class GondolinRuntime:
    """Adapter seam for Gondolin microVM runtime (plugged in when gondolin is installed)."""

    name = "gondolin"

    def check(self) -> dict[str, Any]:
        exe = shutil.which("gondolin")
        if not exe:
            return {
                "backend": self.name,
                "available": False,
                "verified": False,
                "isolation": "linux-microvm",
                "docker_required": False,
                "detail": "gondolin CLI not installed on host (plug in at end via npm/brew; bare-metal runtime active).",
            }
        try:
            proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
            ver = (proc.stdout or proc.stderr).strip() or "unknown"
        except Exception as exc:
            return {
                "backend": self.name,
                "available": False,
                "verified": False,
                "isolation": "linux-microvm",
                "docker_required": False,
                "detail": f"gondolin probe failed: {exc}",
            }
        return {
            "backend": self.name,
            "available": True,
            "verified": False,
            "isolation": "linux-microvm",
            "docker_required": False,
            "detail": f"Found gondolin ({ver}) at {exe}; guest boot unverified until first VM probe.",
        }

    def image_digest(self) -> str:
        info = self.check()
        return sha256_json({"backend": self.name, "detail": info["detail"]})


def get_runtime(name: str = "bare-metal") -> BareMetalRuntime:
    if name in ("bare-metal", "local", "sandbox"):
        return BareMetalRuntime()
    if name == "gondolin":
        g = GondolinRuntime()
        info = g.check()
        if not info["available"]:
            raise RuntimeError(f"Gondolin runtime requested but unavailable: {info['detail']}")
        raise RuntimeError(
            "Gondolin CLI detected, but guest VM bridge execution is not yet verified in this environment; "
            "run with --runtime bare-metal until Gondolin guest boot is verified."
        )
    raise ValueError(f"Unknown runtime backend: {name}")
