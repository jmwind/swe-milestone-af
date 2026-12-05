"""9-milestone (M0-M8) historical Web pack grounded in navidrome/navidrome v0.57.0 -> v0.58.0 (SWE-Milestone-data).

Compares Vanilla Web (`none@web-vanilla-m8`) vs. pinned Expo Exact (`expo-exact@892fe750-m8`)
across 9 cumulative browser releases graded by independent Playwright Chromium checks,
culminating in an M7 -> M8 browser storage upgrade continuity check.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json
from .room_list_web import EXACT_DIR, _find_bun, _prepare_web_dist

PACK_ID = "navidrome-library-web-m8"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "navidrome-web-m8-playwright-1.0.0"
GRADER_SCRIPT = Path(__file__).resolve().parent / "grade_navidrome_web_m8.mjs"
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
        "milestone_004",
        "milestone_005",
        "milestone_006",
        "milestone_002",
        "milestone_001",
        "milestone_008",
    ],
}

MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Upstream milestone_003_sub-01: Track Scan & Reload Persistence",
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
        "title": "Upstream milestone_003_sub-02..03: Multi-Library Switcher & Scoped Delete",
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
    "M3": {
        "id": "M3",
        "title": "Upstream milestone_004: Track Tombstones & Stale-Scan Protection",
        "brief": (
            "Retain M0-M2 and add timestamped tombstone protection:\n"
            '1. `scan_track` and `delete_track` accept optional integer `"ts"` (default `0`).\n'
            "2. When `delete_track` runs with `ts`, remove the track and persist a tombstone (`deleted_ts = max(prev, ts)`) across page reloads.\n"
            "3. Any subsequent `scan_track` for that track with `ts <= deleted_ts` (including after reload) MUST NOT resurrect it.\n"
            "4. A strictly newer `scan_track` with `ts > deleted_ts` clears the tombstone and re-adds the track."
        ),
        "public_cases": [],
    },
    "M4": {
        "id": "M4",
        "title": "Upstream milestone_005: Metadata Normalization & Artist Filter",
        "brief": (
            "Retain M0-M3 and add:\n"
            '1. Extend `scan_track` with optional `"album": str`, `"year": int`, `"duration_sec": int`.\n'
            '2. Normalize missing or whitespace-only `album` to `"Unknown Album"` (default `year = 0`, `duration_sec = 0`), and render the normalized album text inside each track listitem.\n'
            '3. Add `<select aria-label="Artist">` with `<option value="all">All Artists</option>` plus an `<option value="<artist>">` for every seen artist.\n'
            "4. Artist filter composes (AND) with Library filter and Search filter."
        ),
        "public_cases": [],
    },
    "M5": {
        "id": "M5",
        "title": "Upstream milestone_006: Favorites Toggle & Multi-Mode Sort",
        "brief": (
            "Retain M0-M4 and add:\n"
            '1. Handle `{"op":"star_track","track_id":str,"starred":bool}` (default `false`, persisted across reload).\n'
            '2. Add an accessible checkbox `<input type="checkbox" aria-label="Favorites only">` (or accessible checkbox/button labeled `"Favorites only"`), persisted across reload, filtering visible tracks to `starred === true` when enabled.\n'
            '3. Add `<select aria-label="Sort">` with options `title` (default: title asc case-insensitive, tie-break `track_id` asc), `year_desc` (`year` desc, tie-break title asc, `track_id` asc), and `duration_desc` (`duration_sec` desc, tie-break title asc, `track_id` asc). Persist selected sort across reload.'
        ),
        "public_cases": [],
    },
    "M6": {
        "id": "M6",
        "title": "Upstream milestone_002: Play Stats & Most-Played Sorting",
        "brief": (
            "Retain M0-M5 and add:\n"
            "1. Track `play_count` (int, default `0`) and `last_played_ts` (int, default `0`) per track, persisted across reload.\n"
            '2. Handle `{"op":"play_track","track_id":str,"ts":int}` incrementing `play_count` by 1 and setting `last_played_ts = max(last_played_ts, ts)`.\n'
            '3. Add `<option value="most_played">` to `<select aria-label="Sort">`: sort by `play_count` desc, tie-break `last_played_ts` desc, then `title` asc (case-insensitive), then `track_id` asc.'
        ),
        "public_cases": [],
    },
    "M7": {
        "id": "M7",
        "title": "Upstream milestone_001: Smart Playlists",
        "brief": (
            "Retain M0-M6 and add:\n"
            '1. Handle `{"op":"create_playlist","playlist_id":str,"name":str,"min_plays":int,"favorites_only":bool,"library_id":str}` (upsert by `playlist_id`, persisted across reload; defaults: `min_plays=0`, `favorites_only=false`, `library_id="all"`).\n'
            '2. Add `<select aria-label="Playlist">` with `<option value="all">All Tracks</option>` plus `<option value="<playlist_id>">` for every created playlist.\n'
            "3. Selecting a playlist filters tracks matching all rules (`play_count >= min_plays`, if `favorites_only` then `starred === true`, if `library_id` != `all` then `track.library_id === playlist.library_id`), composed with active Library/Artist/Search/Favorites filters and active Sort. Persist selected playlist across reload."
        ),
        "public_cases": [],
    },
    "M8": {
        "id": "M8",
        "title": "Upstream milestone_008: Track Pinning + M7->M8 Persisted State Migration",
        "brief": (
            "Retain M0-M7 and add:\n"
            '1. Handle `{"op":"pin_track","track_id":str,"pinned":bool}` (default `false`, persisted across reload).\n'
            "2. Pinned tracks (`pinned === true`) ALWAYS sort before unpinned tracks under EVERY sort mode (`title`, `year_desc`, `duration_desc`, `most_played`), preserving the active sort order within pinned and within unpinned tracks, while still respecting all active filters (Library, Artist, Search, Favorites only, Playlist).\n"
            "3. CRITICAL M7 -> M8 UPGRADE CONTINUITY: Existing users upgrading from M7 browser storage (whose stored tracks, tombstones, playlists, and filter/sort preferences do NOT yet have a `pinned` field) MUST keep all their M7 data intact with `pinned` defaulting to `false`, keep tombstones enforced, and persist newly pinned tracks across reload."
        ),
        "public_cases": [],
    },
}


@dataclass
class NavidromeM8GradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


class NavidromeLibraryWebM8Pack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
    migration_milestones = ("M8",)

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
                'Keep a stable app id (`"id": "com.af.navidrome"` in `app.json` and `export const appId = "com.af.navidrome";` in `app.ts`) '
                "and backward-compatible `storage.fs` JSON schemas so persisted user state upgrades cleanly across releases.\n"
                f"You can inspect working Exact patterns in `{EXACT_DIR}/docs/patterns/one-screen/` and verify your build with "
                f"`EXACT_APP_DIR=$(pwd) bun {EXACT_DIR}/host/web/build.mjs af-navidrome-web-m8`."
            )
        return "## Vanilla Web Target (framework=none)\nEmit a self-contained `index.html` using standard HTML/CSS/JS and `localStorage`."

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, []

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> NavidromeM8GradeResult:
        bun = _find_bun()
        assert bun
        with tempfile.TemporaryDirectory(prefix="swe-af-navi8-") as tmp:
            tmp_dir = Path(tmp)
            # Copy into identically named 'app/' dirs so Exact's storage namespace matches across M7->M8
            cand_src = tmp_dir / "cand_wrap" / "app"
            shutil.copytree(candidate_dir, cand_src)
            cand_dist = tmp_dir / "cand_dist"
            ok, msg = _prepare_web_dist(cand_src, cand_dist)
            if not ok:
                return NavidromeM8GradeResult(
                    False,
                    0,
                    1,
                    False if milestone_id == "M8" else None,
                    [{"id": "NAVI8.build", "mandatory": True, "passed": False, "detail": msg, "elapsed_ms": 0.0}],
                    {"total_eval_seconds": 0.0},
                )

            prior_arg = "NONE"
            if milestone_id == "M8" and prior_m2_dir is not None:
                p_src = tmp_dir / "prior_wrap" / "app"
                shutil.copytree(prior_m2_dir, p_src)
                p_dist = tmp_dir / "prior_dist"
                ok2, msg2 = _prepare_web_dist(p_src, p_dist)
                if not ok2:
                    return NavidromeM8GradeResult(
                        False,
                        0,
                        1,
                        False,
                        [{"id": "M8.prior_m7_build", "mandatory": True, "passed": False, "detail": msg2, "elapsed_ms": 0.0}],
                        {"total_eval_seconds": 0.0},
                    )
                prior_arg = str(p_dist)

            proc = subprocess.run(
                [bun, str(GRADER_SCRIPT), str(cand_dist), milestone_id, prior_arg],
                capture_output=True,
                text=True,
                timeout=180,
            )
            if proc.returncode != 0:
                return NavidromeM8GradeResult(
                    False,
                    0,
                    1,
                    False if milestone_id == "M8" else None,
                    [{"id": "NAVI8.playwright", "mandatory": True, "passed": False, "detail": (proc.stderr or proc.stdout).strip()[:500], "elapsed_ms": 0.0}],
                    {"total_eval_seconds": 0.0},
                )
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            return NavidromeM8GradeResult(
                passed=bool(data["passed"]),
                mandatory_passed=int(data["mandatory_passed"]),
                mandatory_total=int(data["mandatory_total"]),
                migration_passed=data.get("migration_passed"),
                requirements=data["requirements"],
                performance=data["performance"],
            )
