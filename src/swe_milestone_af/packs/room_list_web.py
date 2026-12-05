"""Room List Web task pack: real independent Playwright Chromium grader comparing vanilla web vs. pinned Expo Exact."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json

PACK_ID = "room-list-web"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "web-playwright-chromium-1.0.0"

REPO_ROOT = Path(__file__).resolve().parents[3]
EXACT_DIR = REPO_ROOT / ".vendor" / "exact"
GRADER_SCRIPT = Path(__file__).resolve().parent / "grade_room_list_web.mjs"


def _find_bun() -> str | None:
    pinned = Path.home() / ".bun-1.4.2" / "bin" / "bun"
    if pinned.exists():
        return str(pinned)
    return shutil.which("bun")


MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Parity: Accessible event-driven room list in browser DOM",
        "brief": (
            "Build a browser web app implementing the Room List.\n"
            "Accessible UI Contract (exercised by an independent Playwright Chromium grader):\n"
            '1. An `<input aria-label="Event JSON" type="text">` and a `<button>Send Event</button>` that parses the JSON event from the input and applies it.\n'
            '2. Events: `{"op":"upsert_room","room_id":str,"name":str,"last_activity_ts":int,"unread":bool}`.\n'
            '3. Render visible rooms in order (`last_activity_ts` descending, tie-break `room_id` ascending) as elements with `role="listitem"` and `data-room-id="<room_id>"` showing the room name and id.'
        ),
        "public_cases": [
            {"op": "upsert_room", "room_id": "r_a", "name": "Alpha", "last_activity_ts": 100, "unread": False},
            {"op": "upsert_room", "room_id": "r_c", "name": "Gamma", "last_activity_ts": 200, "unread": True},
        ],
    },
    "M1": {
        "id": "M1",
        "title": "Feature: Accessible live unread filter",
        "brief": (
            "Retain M0 behavior and add an accessible checkbox `<input type=\"checkbox\" aria-label=\"Unread only\">` (or button labeled 'Unread only'). "
            "When checked, only rooms with `unread === true` are rendered; incoming `upsert_room` or `set_unread` events immediately update membership and order."
        ),
        "public_cases": [],
    },
    "M2": {
        "id": "M2",
        "title": "State: Persistent leave and filter across reload",
        "brief": (
            "Retain M0-M1 behavior and persist rooms, active unread filter, and leave tombstones in browser storage (`localStorage` or Exact storage) across page reloads. "
            'Handle event `{"op":"leave_room","room_id":str,"ts":int}`: remove the room and record `left_ts`. '
            "After reload, a stale `upsert_room` with `last_activity_ts <= left_ts` must NOT resurrect the room; `last_activity_ts > left_ts` re-adds it."
        ),
        "public_cases": [],
    },
    "M3": {
        "id": "M3",
        "title": "Evolution: Persistent name-sort selector with M2 browser storage migration",
        "brief": (
            "Retain M0-M2 behavior and add an accessible `<select aria-label=\"Sort\">` with options `activity` and `name` (or buttons 'Sort by Activity' / 'Sort by Name'). "
            "In `name` mode, sort by `name.toLowerCase()` ascending, tie-break `room_id` ascending. "
            "CRITICAL MIGRATION REQUIREMENT: Existing users upgrading from M2 persisted browser storage (which has no sort preference) "
            "must keep their rooms, leave tombstones, unread filter, and default to `activity` sort until they change it. Once changed to `name`, persist across reload."
        ),
        "public_cases": [],
    },
}


@dataclass
class WebGradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


def _prepare_web_dist(src_dir: Path, out_dir: Path) -> tuple[bool, str]:
    """If src_dir is an Exact app (has app.contract), compile it via real Expo Exact; else serve vanilla HTML."""
    if (src_dir / "app.contract").exists():
        bun = _find_bun()
        if not bun or not EXACT_DIR.exists():
            return False, "Exact checkout or bun not available"
        # Ensure app.json exists for Exact web build
        if not (src_dir / "app.json").exists():
            (src_dir / "app.json").write_text(
                json.dumps(
                    {
                        "name": "RoomList",
                        "short_name": "RoomList",
                        "id": "com.af.roomlist",
                        "start_url": "/",
                        "display": "standalone",
                        "app": {"id": "com.af.roomlist", "name": "RoomList"},
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        env = dict(os.environ)
        env["EXACT_APP_DIR"] = str(src_dir.resolve())
        env["RUSTUP_HOME"] = env.get("RUSTUP_HOME") or str(Path.home() / ".rustup")
        env["CARGO_HOME"] = env.get("CARGO_HOME") or str(Path.home() / ".cargo")
        env["PATH"] = f"{Path.home() / '.bun-1.4.2' / 'bin'}:{Path.home() / '.cargo' / 'bin'}:{env.get('PATH', '')}"
        proc = subprocess.run(
            [bun, "host/web/build.mjs", "af-room-list-web"],
            cwd=str(EXACT_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()[:600]
            return False, f"Exact web build failed (rc={proc.returncode}): {err}"
        dist = src_dir / "target" / "web-dist"
        if not dist.exists():
            dist = EXACT_DIR / "host" / "web" / "dist"
        if not dist.exists():
            return False, "Exact web build succeeded but target/web-dist not found"
        shutil.copytree(dist, out_dir, dirs_exist_ok=True)
        return True, "ok"

    if (src_dir / "index.html").exists():
        shutil.copytree(src_dir, out_dir, dirs_exist_ok=True)
        return True, "ok"
    return False, "Missing index.html (for vanilla web) or app.contract (for Expo Exact)"


class RoomListWebPack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2", "M3"]

    def pack_digest(self) -> str:
        return sha256_json({"pack_id": PACK_ID, "version": PACK_VERSION, "milestones": MILESTONES})

    def grader_digest(self) -> str:
        return sha256_json(
            {"grader_version": GRADER_VERSION, "script": GRADER_SCRIPT.read_text(encoding="utf-8") if GRADER_SCRIPT.exists() else ""}
        )

    def summary(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "version": self.version,
            "grader_version": self.grader_version,
            "pack_digest": self.pack_digest(),
            "grader_digest": self.grader_digest(),
            "milestones": self.milestone_order,
            "provenance": {
                "classification": "history-inspired",
                "upstream_reference": "element-hq/element-web v1.11.95..v1.11.97 room-list",
                "interface": "browser-accessible-dom-playwright",
            },
        }

    def check_prerequisites(self) -> tuple[bool, str]:
        bun = _find_bun()
        if not bun:
            return False, "bun not found on host"
        pw = EXACT_DIR / "node_modules" / "playwright-core"
        if not pw.exists():
            return False, f"playwright-core not installed under {EXACT_DIR}/node_modules"
        return True, "ok"

    def milestone_brief(self, milestone_id: str) -> dict[str, Any]:
        return MILESTONES[milestone_id]

    def m0_fixed_transcript(self) -> list[dict[str, Any]]:
        return []

    def framework_prompt_hint(self, framework_key: str) -> str:
        if framework_key == "expo-exact":
            return (
                "## Expo Exact Target Instructions\n"
                "Emit `app.contract` (Exact Contract declarative UI), `app.ts` (TypeScript data source), and `app.json`.\n"
                "Export `export const appId = 'com.exact.roomlist';` in `app.ts` so `storage.fs` persists cleanly across builds.\n"
                f"You can inspect working Exact examples in `{EXACT_DIR}/docs/patterns/one-screen/` and `{EXACT_DIR}/apps/hello/app.json`.\n"
                f"To verify compilation locally, run: `EXACT_APP_DIR=$(pwd) bun {EXACT_DIR}/host/web/build.mjs af-room-list-web`.\n"
                "Ensure your `app.contract` exposes the accessible controls required by the contract (Event JSON input, Send Event button, listitems with data-room-id / room_id text, Unread only control, Sort control) and persists state via `storage.fs` or `localStorage`."
            )
        return (
            "## Vanilla Web Platform Target Instructions (framework=none)\n"
            "Emit a self-contained `index.html` using only standard HTML/CSS/JavaScript and `localStorage` (no frameworks or external CDNs)."
        )

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, [{"case": "web_public", "passed": False, "detail": "Use full Playwright grader"}]

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> WebGradeResult:
        bun = _find_bun()
        if not bun:
            raise RuntimeError("bun not found for Playwright browser grader")

        with tempfile.TemporaryDirectory(prefix="swe-af-web-eval-") as tmp:
            tmp_dir = Path(tmp)
            # Copy into identically named 'app/' dirs so Exact's default storage.fs namespace matches across M2->M3
            cand_src = tmp_dir / "cand_wrap" / "app"
            shutil.copytree(candidate_dir, cand_src)
            cand_dist = tmp_dir / "cand_dist"
            ok, msg = _prepare_web_dist(cand_src, cand_dist)
            if not ok:
                return WebGradeResult(
                    passed=False,
                    mandatory_passed=0,
                    mandatory_total=1,
                    migration_passed=False if milestone_id == "M3" else None,
                    requirements=[{"id": "WEB.build", "mandatory": True, "passed": False, "detail": msg, "elapsed_ms": 0.0}],
                    performance={"total_eval_seconds": 0.0},
                )

            prior_arg = "NONE"
            if milestone_id == "M3" and prior_m2_dir is not None:
                m2_src = tmp_dir / "m2_wrap" / "app"
                shutil.copytree(prior_m2_dir, m2_src)
                m2_dist = tmp_dir / "m2_dist"
                ok2, msg2 = _prepare_web_dist(m2_src, m2_dist)
                if not ok2:
                    return WebGradeResult(
                        passed=False,
                        mandatory_passed=0,
                        mandatory_total=1,
                        migration_passed=False,
                        requirements=[{"id": "M3.prior_m2_build", "mandatory": True, "passed": False, "detail": msg2, "elapsed_ms": 0.0}],
                        performance={"total_eval_seconds": 0.0},
                    )
                prior_arg = str(m2_dist)

            proc = subprocess.run(
                [bun, str(GRADER_SCRIPT), str(cand_dist), milestone_id, prior_arg],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip()[:600]
                return WebGradeResult(
                    passed=False,
                    mandatory_passed=0,
                    mandatory_total=1,
                    migration_passed=False if milestone_id == "M3" else None,
                    requirements=[{"id": "WEB.playwright_exec", "mandatory": True, "passed": False, "detail": err, "elapsed_ms": 0.0}],
                    performance={"total_eval_seconds": 0.0},
                )
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            return WebGradeResult(
                passed=bool(data["passed"]),
                mandatory_passed=int(data["mandatory_passed"]),
                mandatory_total=int(data["mandatory_total"]),
                migration_passed=data.get("migration_passed"),
                requirements=data["requirements"],
                performance=data["performance"],
            )
