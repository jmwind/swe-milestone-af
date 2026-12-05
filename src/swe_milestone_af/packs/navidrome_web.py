"""Historical Web pack grounded in navidrome/navidrome v0.57.0 -> v0.58.0 (SWE-Milestone-data).

Maps upstream milestone_003_sub-01..04 (Multi-Library Persistence, Scanner, API, and UI Switcher)
for comparing `none@web-vanilla` vs. pinned `expo-exact@892fe750` via independent Playwright Chromium grading.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json
from .room_list_web import EXACT_DIR, _find_bun, _prepare_web_dist

PACK_ID = "navidrome-library-web"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "navidrome-web-playwright-1.0.0"
GRADER_SCRIPT = Path(__file__).resolve().parent / "grade_navidrome_web.mjs"
PROVENANCE = {
    "classification": "historical-replay-translation",
    "upstream_repo": "navidrome/navidrome",
    "upstream_releases": "v0.57.0..v0.58.0",
    "upstream_dataset": "DeepCommit-ai/SWE-Milestone-data/navidrome_navidrome_v0.57.0_v0.58.0",
    "upstream_milestone_ids": [
        "milestone_003_sub-01",
        "milestone_003_sub-02",
        "milestone_003_sub-03",
        "milestone_003_sub-04",
    ],
}

MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Upstream milestone_003_sub-01: Track scan & persistence across reload",
        "brief": (
            "Build a browser music library app with:\n"
            '1. `<input aria-label="Event JSON" type="text">` and `<button>Send Event</button>`.\n'
            '2. Handle `{"op":"scan_track","track_id":str,"title":str,"artist":str,"library_id":str}` and persist tracks across page reload.\n'
            '3. Render visible tracks sorted by `title` ascending (case-insensitive, tie-break `track_id` asc) as elements with `role="listitem"` and `data-track-id="<track_id>"`.'
        ),
        "public_cases": [],
    },
    "M1": {
        "id": "M1",
        "title": "Upstream milestone_003_sub-02..04: Multi-Library Switcher & Scoped Delete",
        "brief": (
            "Retain M0 and add:\n"
            '1. `<select aria-label="Library">` with `<option value="all">All Libraries</option>` plus an `<option value="<library_id>">` for every seen `library_id`.\n'
            '2. Handle `{"op":"delete_track","track_id":str,"library_id":str}` removing only that track from its library.\n'
            "3. Selecting a library filters visible tracks to that library; selecting `all` shows tracks from all libraries."
        ),
        "public_cases": [],
    },
    "M2": {
        "id": "M2",
        "title": "Upstream milestone_003_sub-04: Persistent Selected Library + Live Search",
        "brief": (
            "Retain M0-M1 and add:\n"
            "1. Persist the currently selected library in browser storage across page reloads.\n"
            '2. Add `<input type="search" aria-label="Search">` that filters visible tracks (within the active library) where `title` or `artist` contains the query (case-insensitive).'
        ),
        "public_cases": [],
    },
}


@dataclass
class NavidromeGradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


class NavidromeLibraryWebPack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2"]

    def pack_digest(self) -> str:
        return sha256_json({"pack_id": PACK_ID, "version": PACK_VERSION, "milestones": MILESTONES, "provenance": PROVENANCE})

    def grader_digest(self) -> str:
        return sha256_json({"grader_version": GRADER_VERSION, "script": GRADER_SCRIPT.read_text(encoding="utf-8") if GRADER_SCRIPT.exists() else ""})

    def summary(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "version": self.version,
            "grader_version": self.grader_version,
            "pack_digest": self.pack_digest(),
            "grader_digest": self.grader_digest(),
            "milestones": self.milestone_order,
            "provenance": PROVENANCE,
        }

    def check_prerequisites(self) -> tuple[bool, str]:
        if not _find_bun():
            return False, "bun not found"
        if not (EXACT_DIR / "node_modules" / "playwright-core").exists():
            return False, "playwright-core not installed"
        return True, "ok"

    def milestone_brief(self, milestone_id: str) -> dict[str, Any]:
        return MILESTONES[milestone_id]

    def m0_fixed_transcript(self) -> list[dict[str, Any]]:
        return []

    def framework_prompt_hint(self, framework_key: str) -> str:
        if framework_key == "expo-exact":
            return (
                "## Expo Exact Target Instructions\n"
                "Build a real Expo Exact app (`app.contract`, `app.ts`, `app.json`) compiled by `bun host/web/build.mjs`.\n"
                f"You can inspect working Exact patterns in `{EXACT_DIR}/docs/patterns/one-screen/` and verify your build with "
                f"`EXACT_APP_DIR=$(pwd) bun {EXACT_DIR}/host/web/build.mjs af-navidrome-web`."
            )
        return "## Vanilla Web Target (framework=none)\nEmit a self-contained `index.html` using standard HTML/CSS/JS and `localStorage`."

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, []

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> NavidromeGradeResult:
        bun = _find_bun()
        assert bun
        with tempfile.TemporaryDirectory(prefix="swe-af-navi-") as tmp:
            cand_dist = Path(tmp) / "dist"
            ok, msg = _prepare_web_dist(candidate_dir, cand_dist)
            if not ok:
                return NavidromeGradeResult(
                    False, 0, 1, None,
                    [{"id": "NAVI.build", "mandatory": True, "passed": False, "detail": msg, "elapsed_ms": 0.0}],
                    {"total_eval_seconds": 0.0},
                )
            proc = subprocess.run(
                [bun, str(GRADER_SCRIPT), str(cand_dist), milestone_id, "NONE"],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode != 0:
                return NavidromeGradeResult(
                    False, 0, 1, None,
                    [{"id": "NAVI.playwright", "mandatory": True, "passed": False, "detail": (proc.stderr or proc.stdout).strip()[:500], "elapsed_ms": 0.0}],
                    {"total_eval_seconds": 0.0},
                )
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            return NavidromeGradeResult(
                passed=bool(data["passed"]),
                mandatory_passed=int(data["mandatory_passed"]),
                mandatory_total=int(data["mandatory_total"]),
                migration_passed=data.get("migration_passed"),
                requirements=data["requirements"],
                performance=data["performance"],
            )
