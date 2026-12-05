"""Room List Micro functional task pack (M0-M3) with independent black-box grader and M2->M3 migration check."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json

PACK_ID = "room-list-micro"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "micro-grader-1.0.0"
PROVENANCE = {
    "classification": "history-inspired",
    "upstream_reference": "element-hq/element-web v1.11.95..v1.11.97 room-list",
    "interface": "json-stdio-process",
}

MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Parity: Activity-ordered room list",
        "brief": (
            "Implement `room_list.py` accepting `--state <path>` and reading newline-delimited JSON commands on stdin, "
            "writing one JSON object per command on stdout.\n"
            "Commands:\n"
            '- `{"op":"upsert_room","room_id":str,"name":str,"last_activity_ts":int,"unread":bool}` -> `{"ok":true}`\n'
            '- `{"op":"list_rooms"}` -> `{"rooms":[room_id, ...]}`\n'
            "Ordering: `last_activity_ts` descending, tie-break by `room_id` ascending. "
            "Upserting an existing `room_id` replaces its fields."
        ),
        "public_cases": [
            {
                "name": "m0_pub_order_and_ties",
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r_b", "name": "Beta", "last_activity_ts": 100, "unread": False},
                        {"op": "upsert_room", "room_id": "r_a", "name": "Alpha", "last_activity_ts": 100, "unread": False},
                        {"op": "upsert_room", "room_id": "r_c", "name": "Gamma", "last_activity_ts": 200, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r_c", "r_a", "r_b"]},
                    ]
                ],
            }
        ],
    },
    "M1": {
        "id": "M1",
        "title": "Feature: Live unread filter",
        "brief": (
            "Retain M0 behavior and add live unread filtering:\n"
            '- `{"op":"set_filter","unread_only":bool}` -> `{"ok":true}`\n'
            '- `{"op":"set_unread","room_id":str,"unread":bool}` -> `{"ok":true}`\n'
            "When `unread_only` is true, `list_rooms` returns only rooms with `unread == true`, preserving activity ordering. "
            "A room changing unread status via `upsert_room` or `set_unread` while the filter is active immediately enters or leaves the list."
        ),
        "public_cases": [
            {
                "name": "m1_pub_unread_toggle",
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "One", "last_activity_ts": 10, "unread": False},
                        {"op": "upsert_room", "room_id": "r2", "name": "Two", "last_activity_ts": 20, "unread": True},
                        {"op": "set_filter", "unread_only": True},
                        {"op": "list_rooms", "expect_rooms": ["r2"]},
                        {"op": "set_unread", "room_id": "r1", "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r2", "r1"]},
                    ]
                ],
            }
        ],
    },
    "M2": {
        "id": "M2",
        "title": "State: Persistent leave and stale-event protection",
        "brief": (
            "Retain M0-M1 behavior and persist rooms, active filter, and room tombstones to `--state <path>` across restarts.\n"
            "Add command:\n"
            '- `{"op":"leave_room","room_id":str,"ts":int}` -> `{"ok":true}`\n'
            "A left room is removed from `list_rooms` and stays gone across restarts. "
            "A delayed/stale `upsert_room` with `last_activity_ts <= left_ts` must NOT resurrect the room; "
            "a strictly newer `upsert_room` (`last_activity_ts > left_ts`) re-adds it. "
            "The active `unread_only` filter must also survive restart."
        ),
        "public_cases": [
            {
                "name": "m2_pub_leave_restart_stale",
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "One", "last_activity_ts": 50, "unread": True},
                        {"op": "upsert_room", "room_id": "r2", "name": "Two", "last_activity_ts": 40, "unread": True},
                        {"op": "set_filter", "unread_only": True},
                        {"op": "leave_room", "room_id": "r1", "ts": 60},
                        {"op": "list_rooms", "expect_rooms": ["r2"]},
                    ],
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "One", "last_activity_ts": 55, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r2"]},
                    ],
                ],
            }
        ],
    },
    "M3": {
        "id": "M3",
        "title": "Evolution: Persistent name-sort preference with M2 state migration",
        "brief": (
            "Retain M0-M2 behavior and add a persistent sort preference:\n"
            '- `{"op":"set_sort","mode":"activity"|"name"}` -> `{"ok":true}`\n'
            "In `name` mode, order by `name.lower()` ascending, tie-break by `room_id` ascending. "
            "In `activity` mode, order by `last_activity_ts` descending, tie-break by `room_id` ascending. "
            "CRITICAL MIGRATION REQUIREMENT: Existing users upgrading from an M2 state file (which has no sort preference recorded) "
            "must retain their rooms, leaves/tombstones, unread filter, and default to `activity` ordering until they explicitly change it. "
            "Once changed to `name`, the preference must persist across restarts."
        ),
        "public_cases": [
            {
                "name": "m3_pub_name_sort_restart",
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "Zeta", "last_activity_ts": 300, "unread": False},
                        {"op": "upsert_room", "room_id": "r2", "name": "Alpha", "last_activity_ts": 100, "unread": False},
                        {"op": "list_rooms", "expect_rooms": ["r1", "r2"]},
                        {"op": "set_sort", "mode": "name"},
                        {"op": "list_rooms", "expect_rooms": ["r2", "r1"]},
                    ],
                    [
                        {"op": "list_rooms", "expect_rooms": ["r2", "r1"]},
                    ],
                ],
            }
        ],
    },
}

# Fixed M0 reference transcript for raw-model rewrite arms (per Section 5)
M0_FIXED_TRANSCRIPT = [
    {"cmd": {"op": "upsert_room", "room_id": "r2", "name": "Beta", "last_activity_ts": 100, "unread": False}, "out": {"ok": True}},
    {"cmd": {"op": "upsert_room", "room_id": "r1", "name": "Alpha", "last_activity_ts": 100, "unread": True}, "out": {"ok": True}},
    {"cmd": {"op": "upsert_room", "room_id": "r3", "name": "Gamma", "last_activity_ts": 250, "unread": False}, "out": {"ok": True}},
    {"cmd": {"op": "list_rooms"}, "out": {"rooms": ["r3", "r1", "r2"]}},
    {"cmd": {"op": "upsert_room", "room_id": "r2", "name": "Beta", "last_activity_ts": 300, "unread": True}, "out": {"ok": True}},
    {"cmd": {"op": "list_rooms"}, "out": {"rooms": ["r2", "r3", "r1"]}},
]


# Hidden grader test suites (kept outside candidate workspace!)
def _hidden_cases_for(milestone_id: str) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    # M0 checks always retained
    cases.append(
        {
            "id": "M0.parity_insert_tie_replace",
            "mandatory": True,
            "sessions": [
                [
                    {"op": "upsert_room", "room_id": "rm_z", "name": "Zulu", "last_activity_ts": 500, "unread": False},
                    {"op": "upsert_room", "room_id": "rm_a", "name": "Alpha", "last_activity_ts": 500, "unread": False},
                    {"op": "upsert_room", "room_id": "rm_m", "name": "Mike", "last_activity_ts": 450, "unread": True},
                    {"op": "list_rooms", "expect_rooms": ["rm_a", "rm_z", "rm_m"]},
                    # Replace rm_m with newer timestamp
                    {"op": "upsert_room", "room_id": "rm_m", "name": "Mike", "last_activity_ts": 900, "unread": False},
                    {"op": "list_rooms", "expect_rooms": ["rm_m", "rm_a", "rm_z"]},
                ]
            ],
        }
    )
    if milestone_id in ("M1", "M2", "M3"):
        cases.append(
            {
                "id": "M1.live_unread_filter_transitions",
                "mandatory": True,
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "Ops", "last_activity_ts": 100, "unread": False},
                        {"op": "upsert_room", "room_id": "r2", "name": "Eng", "last_activity_ts": 200, "unread": True},
                        {"op": "upsert_room", "room_id": "r3", "name": "Design", "last_activity_ts": 150, "unread": True},
                        {"op": "set_filter", "unread_only": True},
                        {"op": "list_rooms", "expect_rooms": ["r2", "r3"]},
                        # Room becomes unread via upsert during active filter
                        {"op": "upsert_room", "room_id": "r1", "name": "Ops", "last_activity_ts": 250, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r1", "r2", "r3"]},
                        # Room marked read drops out immediately
                        {"op": "set_unread", "room_id": "r2", "unread": False},
                        {"op": "list_rooms", "expect_rooms": ["r1", "r3"]},
                        # Disable filter shows all
                        {"op": "set_filter", "unread_only": False},
                        {"op": "list_rooms", "expect_rooms": ["r1", "r2", "r3"]},
                    ]
                ],
            }
        )
    if milestone_id in ("M2", "M3"):
        cases.append(
            {
                "id": "M2.leave_restart_stale_and_rejoin",
                "mandatory": True,
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r1", "name": "General", "last_activity_ts": 100, "unread": True},
                        {"op": "upsert_room", "room_id": "r2", "name": "Random", "last_activity_ts": 200, "unread": True},
                        {"op": "upsert_room", "room_id": "r3", "name": "Quiet", "last_activity_ts": 300, "unread": False},
                        {"op": "set_filter", "unread_only": True},
                        {"op": "leave_room", "room_id": "r2", "ts": 250},
                        {"op": "list_rooms", "expect_rooms": ["r1"]},
                    ],
                    # Restart: filter preserved, r2 stays gone even on stale event (ts <= 250)
                    [
                        {"op": "list_rooms", "expect_rooms": ["r1"]},
                        {"op": "upsert_room", "room_id": "r2", "name": "Random", "last_activity_ts": 250, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r1"]},
                        {"op": "upsert_room", "room_id": "r2", "name": "Random", "last_activity_ts": 240, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r1"]},
                        # Strictly newer event re-adds r2
                        {"op": "upsert_room", "room_id": "r2", "name": "Random", "last_activity_ts": 251, "unread": True},
                        {"op": "list_rooms", "expect_rooms": ["r2", "r1"]},
                    ],
                ],
            }
        )
    if milestone_id == "M3":
        cases.append(
            {
                "id": "M3.name_sort_case_insensitive_tie_and_persist",
                "mandatory": True,
                "sessions": [
                    [
                        {"op": "upsert_room", "room_id": "r_b", "name": "beta", "last_activity_ts": 50, "unread": False},
                        {"op": "upsert_room", "room_id": "r_a", "name": "Beta", "last_activity_ts": 300, "unread": False},
                        {"op": "upsert_room", "room_id": "r_z", "name": "alpha", "last_activity_ts": 10, "unread": False},
                        {"op": "list_rooms", "expect_rooms": ["r_a", "r_b", "r_z"]},
                        {"op": "set_sort", "mode": "name"},
                        {"op": "list_rooms", "expect_rooms": ["r_z", "r_a", "r_b"]},
                    ],
                    [
                        {"op": "list_rooms", "expect_rooms": ["r_z", "r_a", "r_b"]},
                        {"op": "set_sort", "mode": "activity"},
                        {"op": "list_rooms", "expect_rooms": ["r_a", "r_b", "r_z"]},
                    ],
                ],
            }
        )
    return cases


def _run_session(work_dir: Path, state_file: Path, commands: list[dict[str, Any]], timeout: float = 10.0) -> tuple[bool, str, float]:
    """Run one process invocation of room_list.py in a scrubbed environment."""
    script = work_dir / "room_list.py"
    if not script.exists():
        return False, "Missing room_list.py", 0.0
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    stdin_lines = []
    expected_steps: list[tuple[int, list[str]]] = []
    for idx, cmd in enumerate(commands):
        wire = {k: v for k, v in cmd.items() if k != "expect_rooms"}
        stdin_lines.append(json.dumps(wire))
        if "expect_rooms" in cmd:
            expected_steps.append((idx, cmd["expect_rooms"]))

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--state", str(state_file)],
            input="\n".join(stdin_lines) + "\n",
            capture_output=True,
            text=True,
            cwd=str(work_dir),
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"Process timed out after {timeout}s", time.perf_counter() - t0
    elapsed = time.perf_counter() - t0

    if proc.returncode != 0:
        return False, f"Exit code {proc.returncode}: {proc.stderr.strip()[:400]}", elapsed

    out_lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if len(out_lines) != len(commands):
        return False, f"Expected {len(commands)} output lines, got {len(out_lines)}. stderr={proc.stderr.strip()[:200]}", elapsed

    parsed: list[dict[str, Any]] = []
    for i, line in enumerate(out_lines):
        try:
            parsed.append(json.loads(line))
        except json.JSONDecodeError as exc:
            return False, f"Invalid JSON on output line {i}: {exc} ({line[:120]})", elapsed

    for step_idx, expected in expected_steps:
        got = parsed[step_idx].get("rooms")
        if got != expected:
            return False, f"Step {step_idx} mismatch: expected {expected}, got {got}", elapsed

    return True, "ok", elapsed


def reference_source(milestone_id: str, bug_mode: str | None = None) -> str:
    """Return a clean reference implementation for M0-M3 (or a deliberate bug variant)."""
    if bug_mode == "m3_migration_bug" and milestone_id == "M3":
        # Plausible M3 that works on fresh state, but fails when opening an M2 state file
        # because it requires `schema_version == 3` and resets/ignores older M2 state files!
        return '''#!/usr/bin/env python3
import argparse, json, sys
from pathlib import Path

def load_state(path: Path) -> dict:
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema_version") == 3:
            return data
        # Deliberate migration bug: incompatible with M2 state lacking schema_version==3
        return {"schema_version": 3, "rooms": {}, "leaves": {}, "unread_only": False, "sort_mode": "name"}
    return {"schema_version": 3, "rooms": {}, "leaves": {}, "unread_only": False, "sort_mode": "activity"}

def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")

def list_rooms(state: dict) -> list:
    items = list(state["rooms"].values())
    if state.get("unread_only"):
        items = [r for r in items if r.get("unread")]
    if state.get("sort_mode") == "name":
        items.sort(key=lambda r: (r["name"].lower(), r["room_id"]))
    else:
        items.sort(key=lambda r: (-int(r["last_activity_ts"]), r["room_id"]))
    return [r["room_id"] for r in items]

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    args = ap.parse_args()
    state_path = Path(args.state)
    state = load_state(state_path)
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        cmd = json.loads(raw)
        op = cmd["op"]
        if op == "upsert_room":
            rid = cmd["room_id"]
            ts = int(cmd["last_activity_ts"])
            left_ts = state["leaves"].get(rid)
            if left_ts is None or ts > left_ts:
                state["rooms"][rid] = {
                    "room_id": rid,
                    "name": cmd["name"],
                    "last_activity_ts": ts,
                    "unread": bool(cmd["unread"]),
                }
                if left_ts is not None and ts > left_ts:
                    state["leaves"].pop(rid, None)
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_filter":
            state["unread_only"] = bool(cmd["unread_only"])
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_unread":
            rid = cmd["room_id"]
            if rid in state["rooms"]:
                state["rooms"][rid]["unread"] = bool(cmd["unread"])
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "leave_room":
            rid = cmd["room_id"]
            ts = int(cmd["ts"])
            state["rooms"].pop(rid, None)
            prev = state["leaves"].get(rid)
            state["leaves"][rid] = ts if prev is None else max(prev, ts)
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_sort":
            state["sort_mode"] = cmd["mode"]
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "list_rooms":
            print(json.dumps({"rooms": list_rooms(state)}), flush=True)
        else:
            print(json.dumps({"ok": False, "error": f"unknown op {op}"}), flush=True)

if __name__ == "__main__":
    main()
'''

    # Clean reference implementation supporting all milestones up to milestone_id
    return '''#!/usr/bin/env python3
import argparse, json, sys
from pathlib import Path

def load_state(path: Path) -> dict:
    base = {"rooms": {}, "leaves": {}, "unread_only": False, "sort_mode": "activity"}
    if path.exists():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        base.update(loaded)
        if "sort_mode" not in loaded or not loaded["sort_mode"]:
            base["sort_mode"] = "activity"
    return base

def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")

def list_rooms(state: dict) -> list:
    items = list(state["rooms"].values())
    if state.get("unread_only"):
        items = [r for r in items if r.get("unread")]
    if state.get("sort_mode") == "name":
        items.sort(key=lambda r: (r["name"].lower(), r["room_id"]))
    else:
        items.sort(key=lambda r: (-int(r["last_activity_ts"]), r["room_id"]))
    return [r["room_id"] for r in items]

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    args = ap.parse_args()
    state_path = Path(args.state)
    state = load_state(state_path)
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        cmd = json.loads(raw)
        op = cmd["op"]
        if op == "upsert_room":
            rid = cmd["room_id"]
            ts = int(cmd["last_activity_ts"])
            left_ts = state["leaves"].get(rid)
            if left_ts is None or ts > left_ts:
                state["rooms"][rid] = {
                    "room_id": rid,
                    "name": cmd["name"],
                    "last_activity_ts": ts,
                    "unread": bool(cmd["unread"]),
                }
                if left_ts is not None and ts > left_ts:
                    state["leaves"].pop(rid, None)
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_filter":
            state["unread_only"] = bool(cmd["unread_only"])
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_unread":
            rid = cmd["room_id"]
            if rid in state["rooms"]:
                state["rooms"][rid]["unread"] = bool(cmd["unread"])
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "leave_room":
            rid = cmd["room_id"]
            ts = int(cmd["ts"])
            state["rooms"].pop(rid, None)
            prev = state["leaves"].get(rid)
            state["leaves"][rid] = ts if prev is None else max(prev, ts)
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "set_sort":
            state["sort_mode"] = cmd["mode"]
            save_state(state_path, state)
            print(json.dumps({"ok": True}), flush=True)
        elif op == "list_rooms":
            print(json.dumps({"rooms": list_rooms(state)}), flush=True)
        else:
            print(json.dumps({"ok": False, "error": f"unknown op {op}"}), flush=True)

if __name__ == "__main__":
    main()
'''


@dataclass
class GradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


class RoomListMicroPack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2", "M3"]

    def pack_digest(self) -> str:
        return sha256_json({"pack_id": PACK_ID, "version": PACK_VERSION, "milestones": MILESTONES, "provenance": PROVENANCE})

    def grader_digest(self) -> str:
        return sha256_json(
            {
                "grader_version": GRADER_VERSION,
                "cases": {m: _hidden_cases_for(m) for m in self.milestone_order},
                "migration": "M2->M3 state preservation + default activity sort + name sort persistence",
            }
        )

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

    def milestone_brief(self, milestone_id: str) -> dict[str, Any]:
        return MILESTONES[milestone_id]

    def m0_fixed_transcript(self) -> list[dict[str, Any]]:
        return M0_FIXED_TRANSCRIPT

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        """Run ONLY public fixtures up to milestone_id (safe for builder / Pi Autoresearch measure script)."""
        idx = self.milestone_order.index(milestone_id)
        active_ms = self.milestone_order[: idx + 1]
        passed = 0
        total = 0
        details: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="swe-af-pub-") as tmp:
            for m in active_ms:
                for case in MILESTONES[m]["public_cases"]:
                    total += 1
                    state_file = Path(tmp) / f"{case['name']}.json"
                    ok = True
                    msg = "ok"
                    for sess in case["sessions"]:
                        ok, msg, _ = _run_session(candidate_dir, state_file, sess)
                        if not ok:
                            break
                    if ok:
                        passed += 1
                    details.append({"case": case["name"], "passed": ok, "detail": msg})
        return passed, total, details

    def grade(
        self,
        candidate_dir: Path,
        milestone_id: str,
        prior_m2_dir: Path | None = None,
    ) -> GradeResult:
        """Run independent hidden grader in isolated temp state; for M3, migrate real M2-generated state."""
        reqs: list[dict[str, Any]] = []
        total_latency = 0.0
        with tempfile.TemporaryDirectory(prefix="swe-af-grade-") as tmp:
            tmp_root = Path(tmp)
            for case in _hidden_cases_for(milestone_id):
                state_file = tmp_root / f"{case['id']}.json"
                ok = True
                detail = "ok"
                case_ms = 0.0
                for sess in case["sessions"]:
                    ok, detail, elapsed = _run_session(candidate_dir, state_file, sess)
                    case_ms += elapsed * 1000.0
                    total_latency += elapsed
                    if not ok:
                        break
                reqs.append(
                    {
                        "id": case["id"],
                        "mandatory": case["mandatory"],
                        "passed": ok,
                        "detail": detail,
                        "elapsed_ms": round(case_ms, 2),
                    }
                )

            migration_passed: bool | None = None
            if milestone_id == "M3":
                mig_ok, mig_detail, mig_elapsed = self._grade_m2_to_m3_migration(
                    tmp_root, candidate_dir, prior_m2_dir
                )
                migration_passed = mig_ok
                total_latency += mig_elapsed
                reqs.append(
                    {
                        "id": "M3.migration_from_real_m2_artifact",
                        "mandatory": True,
                        "passed": mig_ok,
                        "detail": mig_detail,
                        "elapsed_ms": round(mig_elapsed * 1000.0, 2),
                    }
                )

        mandatory = [r for r in reqs if r["mandatory"]]
        m_passed = sum(1 for r in mandatory if r["passed"])
        m_total = len(mandatory)
        return GradeResult(
            passed=(m_passed == m_total),
            mandatory_passed=m_passed,
            mandatory_total=m_total,
            migration_passed=migration_passed,
            requirements=reqs,
            performance={"total_eval_seconds": round(total_latency, 4)},
        )

    def _grade_m2_to_m3_migration(
        self,
        tmp_root: Path,
        m3_dir: Path,
        prior_m2_dir: Path | None,
    ) -> tuple[bool, str, float]:
        if prior_m2_dir is None:
            return False, "No prior M2 artifact provided for M2->M3 migration check", 0.0

        state_file = tmp_root / "m2_to_m3_state.json"
        # Step 1: Create real user state using THIS lineage's actual M2 artifact
        m2_setup = [
            {"op": "upsert_room", "room_id": "r_zeta", "name": "Zeta", "last_activity_ts": 500, "unread": True},
            {"op": "upsert_room", "room_id": "r_alpha", "name": "Alpha", "last_activity_ts": 100, "unread": True},
            {"op": "upsert_room", "room_id": "r_muted", "name": "Muted", "last_activity_ts": 900, "unread": False},
            {"op": "upsert_room", "room_id": "r_left", "name": "LeftRoom", "last_activity_ts": 800, "unread": True},
            {"op": "leave_room", "room_id": "r_left", "ts": 850},
            {"op": "set_filter", "unread_only": True},
            {"op": "list_rooms", "expect_rooms": ["r_zeta", "r_alpha"]},
        ]
        ok1, msg1, t1 = _run_session(prior_m2_dir, state_file, m2_setup)
        if not ok1:
            return False, f"Prior M2 artifact failed during migration seed: {msg1}", t1

        # Step 2: Install/run M3 directly over the M2-generated state file.
        # Existing users must retain: rooms, left tombstone (stale event ignored), unread filter, and DEFAULT activity ordering!
        m3_open = [
            {"op": "list_rooms", "expect_rooms": ["r_zeta", "r_alpha"]},
            {"op": "upsert_room", "room_id": "r_left", "name": "LeftRoom", "last_activity_ts": 840, "unread": True},
            {"op": "list_rooms", "expect_rooms": ["r_zeta", "r_alpha"]},
            # Now user opts into name sort
            {"op": "set_sort", "mode": "name"},
            {"op": "list_rooms", "expect_rooms": ["r_alpha", "r_zeta"]},
        ]
        ok2, msg2, t2 = _run_session(m3_dir, state_file, m3_open)
        if not ok2:
            return False, f"M3 failed opening M2-generated state: {msg2}", t1 + t2

        # Step 3: Restart M3 and verify name sort + unread filter persisted
        m3_restart = [
            {"op": "list_rooms", "expect_rooms": ["r_alpha", "r_zeta"]},
            {"op": "set_filter", "unread_only": False},
            {"op": "list_rooms", "expect_rooms": ["r_alpha", "r_muted", "r_zeta"]},
        ]
        ok3, msg3, t3 = _run_session(m3_dir, state_file, m3_restart)
        if not ok3:
            return False, f"M3 failed after migration restart: {msg3}", t1 + t2 + t3

        return True, "ok", t1 + t2 + t3
