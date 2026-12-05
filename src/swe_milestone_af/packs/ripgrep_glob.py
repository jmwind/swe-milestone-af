"""Historical pack grounded in BurntSushi/ripgrep 14.1.1 -> 15.0.0 (SWE-Milestone-data).

Milestones mapped from upstream milestones.csv:
- M0: Base glob matching (*, ?, [a-z]) + JSON match CLI
- M1: milestone_seed_5f5da48_1_sub-01 (Glob Nested Alternates Support: {a,{b,c}}*.rs)
- M2: milestone_seed_5f5da48_1_sub-02 + milestone_seed_624bbf7_1 (Unclosed Class Toggle + GlobSet multi-pattern match indices)
- M3: milestone_seed_292bc54_1 (JSON Output Replace Support)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json

PACK_ID = "ripgrep-glob"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "ripgrep-glob-grader-1.0.0"
PROVENANCE = {
    "classification": "historical-replay-translation",
    "upstream_repo": "BurntSushi/ripgrep",
    "upstream_releases": "14.1.1..15.0.0",
    "upstream_dataset": "DeepCommit-ai/SWE-Milestone-data/BurntSushi_ripgrep_14.1.1_15.0.0",
    "upstream_milestone_ids": [
        "milestone_seed_5f5da48_1_sub-01",
        "milestone_seed_5f5da48_1_sub-02",
        "milestone_seed_624bbf7_1",
        "milestone_seed_292bc54_1",
    ],
}

MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Parity: Glob matching (*, ?, [abc], [a-z], [!a]) over JSONL stdio",
        "brief": (
            "Implement a CLI reading JSONL requests on stdin and writing one JSON response per line on stdout.\n"
            'Request: `{"op":"match","pattern":str,"text":str}` -> `{"matched":bool}`.\n'
            "Support `*` (0+ chars), `?` (any 1 char), and character classes `[abc]`, `[a-z]`, `[!a-z]`."
        ),
        "public_cases": [
            {"req": {"op": "match", "pattern": "src/*.rs", "text": "src/main.rs"}, "expect": {"matched": True}},
            {"req": {"op": "match", "pattern": "file_[0-9].txt", "text": "file_a.txt"}, "expect": {"matched": False}},
        ],
    },
    "M1": {
        "id": "M1",
        "title": "Upstream milestone_seed_5f5da48_1_sub-01: Glob Nested Alternates",
        "brief": (
            "Retain M0 and add arbitrarily nested brace alternates `{a,b}` and `{a,{b,c}}` in glob patterns.\n"
            'Example: `src/{lib,{bin,tests}/*.rs}` matches `src/lib`, `src/bin/a.rs`, `src/tests/b.rs`.'
        ),
        "public_cases": [
            {"req": {"op": "match", "pattern": "{a,{b,c}}.rs", "text": "c.rs"}, "expect": {"matched": True}},
        ],
    },
    "M2": {
        "id": "M2",
        "title": "Upstream milestone_seed_5f5da48_1_sub-02 & 624bbf7_1: Unclosed Class Toggle + GlobSet",
        "brief": (
            "Retain M0-M1 and add:\n"
            '1. Optional `"allow_unclosed_class": bool` (default false) on `match` and `globset_match`. '
            "When true, an unclosed `[` is matched as a literal `[` instead of an error/non-match.\n"
            '2. `{"op":"globset_match","patterns":[str,...],"text":str,"allow_unclosed_class":bool}` -> `{"indices":[int,...]}` '
            "returning all 0-based pattern indices that match `text` in ascending order."
        ),
        "public_cases": [],
    },
    "M3": {
        "id": "M3",
        "title": "Upstream milestone_seed_292bc54_1: JSON Output Replace Support",
        "brief": (
            "Retain M0-M2 and add JSON match+replace operation:\n"
            'Request: `{"op":"json_replace","needle":str,"replacement":str,"lines":[str,...]}`\n'
            'Response: `{"matches":[{"line_number":int,"original":str,"replaced":str}, ...]}` (1-based `line_number`, '
            "only lines containing `needle` as a substring, replacing all occurrences of `needle` with `replacement`)."
        ),
        "public_cases": [],
    },
}


def _hidden_cases(milestone_id: str) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = [
        {
            "id": "M0.glob_basic_wildcards_and_classes",
            "steps": [
                ({"op": "match", "pattern": "src/*.rs", "text": "src/lib.rs"}, {"matched": True}),
                ({"op": "match", "pattern": "a?c", "text": "axc"}, {"matched": True}),
                ({"op": "match", "pattern": "a[!0-9]c", "text": "a5c"}, {"matched": False}),
                ({"op": "match", "pattern": "a[a-f]c", "text": "adc"}, {"matched": True}),
            ],
        }
    ]
    if milestone_id in ("M1", "M2", "M3"):
        cases.append(
            {
                "id": "M1.ripgrep_nested_alternates",
                "steps": [
                    ({"op": "match", "pattern": "pkg/{core,{net,io}/mod}.rs", "text": "pkg/io/mod.rs"}, {"matched": True}),
                    ({"op": "match", "pattern": "pkg/{core,{net,io}/mod}.rs", "text": "pkg/core.rs"}, {"matched": True}),
                    ({"op": "match", "pattern": "pkg/{core,{net,io}/mod}.rs", "text": "pkg/fs/mod.rs"}, {"matched": False}),
                ],
            }
        )
    if milestone_id in ("M2", "M3"):
        cases.append(
            {
                "id": "M2.ripgrep_unclosed_class_and_globset",
                "steps": [
                    ({"op": "match", "pattern": "a[bc", "text": "a[bc", "allow_unclosed_class": True}, {"matched": True}),
                    ({"op": "match", "pattern": "a[bc", "text": "a[bc", "allow_unclosed_class": False}, {"matched": False}),
                    (
                        {"op": "globset_match", "patterns": ["*.rs", "src/{a,{b,c}}.rs", "*.py"], "text": "src/c.rs", "allow_unclosed_class": False},
                        {"indices": [0, 1]},
                    ),
                ],
            }
        )
    if milestone_id == "M3":
        cases.append(
            {
                "id": "M3.ripgrep_json_replace",
                "steps": [
                    (
                        {"op": "json_replace", "needle": "foo", "replacement": "bar", "lines": ["hello foo", "nope", "foo and foo"]},
                        {
                            "matches": [
                                {"line_number": 1, "original": "hello foo", "replaced": "hello bar"},
                                {"line_number": 3, "original": "foo and foo", "replaced": "bar and bar"},
                            ]
                        },
                    )
                ],
            }
        )
    return cases


@dataclass
class RipgrepGradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


def _find_rustc() -> str | None:
    p = Path.home() / ".cargo" / "bin" / "rustc"
    return str(p) if p.exists() else shutil.which("rustc")


class RipgrepGlobPack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2", "M3"]

    def pack_digest(self) -> str:
        return sha256_json({"pack_id": PACK_ID, "version": PACK_VERSION, "milestones": MILESTONES, "provenance": PROVENANCE})

    def grader_digest(self) -> str:
        return sha256_json({"grader_version": GRADER_VERSION, "cases": {m: _hidden_cases(m) for m in self.milestone_order}})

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
        return []

    def framework_prompt_hint(self, framework_key: str) -> str:
        if framework_key == "truss":
            repo_root = Path(__file__).resolve().parents[3]
            return (
                "## Pinned Truss 1.0.0 Target Instructions\n"
                "Emit a valid Truss package with `package.truss` and `main.truss`.\n"
                "Use `read_byte() -> UInt16` (256 on EOF, effect `read_stdin`) and `write_byte(b: UInt8)` (effect `write_stdout`) "
                "to implement the JSONL stdin/stdout contract.\n"
                f"You can inspect working Truss examples in `{repo_root}/.vendor/truss/docs/language/08-effects-and-host-interfaces.md`.\n"
                "Verify locally with: `truss lock --offline . && truss check . && truss build .`."
            )
        if framework_key == "none":
            return (
                "Emit a self-contained `main.rs` (Rust std only) OR `ripgrep_glob.py` (Python 3 stdlib only) "
                "implementing the JSONL stdin/stdout contract."
            )
        return f"Emit `ripgrep_glob.py` (or `main.rs`) and required framework manifest for `{framework_key}`."

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, []

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> RipgrepGradeResult:
        t0 = time.perf_counter()
        reqs: list[dict[str, Any]] = []
        proof_replayed = False
        truss_bin = Path(__file__).resolve().parents[3] / ".vendor" / "truss-toolchain" / "bin" / "truss"
        with tempfile.TemporaryDirectory(prefix="swe-af-rg-") as tmp:
            cmd: list[str] | None = None
            if (candidate_dir / "package.truss").exists():
                if not truss_bin.exists():
                    return RipgrepGradeResult(False, 0, 1, None, [{"id": "TRUSS.toolchain", "mandatory": True, "passed": False, "detail": "truss binary missing", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                work = Path(tmp) / "pkg"
                shutil.copytree(candidate_dir, work)
                env = dict(os.environ)
                env["PATH"] = f"{truss_bin.parent}:{Path.home() / '.cargo' / 'bin'}:{env.get('PATH', '')}"
                p_lock = subprocess.run([str(truss_bin), "lock", "--offline", str(work)], env=env, capture_output=True, text=True, timeout=60)
                if p_lock.returncode != 0:
                    return RipgrepGradeResult(False, 0, 1, None, [{"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_lock.stderr or p_lock.stdout).strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                p_chk = subprocess.run([str(truss_bin), "check", str(work)], env=env, capture_output=True, text=True, timeout=120)
                if p_chk.returncode != 0:
                    return RipgrepGradeResult(False, 0, 1, None, [{"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_chk.stderr or p_chk.stdout).strip()[:500], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                proof_replayed = True
                reqs.append({"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": True, "detail": "truss check + proof replay passed", "elapsed_ms": 0.0})
                p_bld = subprocess.run([str(truss_bin), "build", str(work)], env=env, capture_output=True, text=True, timeout=120)
                if p_bld.returncode != 0:
                    return RipgrepGradeResult(False, 0, 1, None, reqs + [{"id": "TRUSS.native_build", "mandatory": True, "passed": False, "detail": (p_bld.stderr or p_bld.stdout).strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                bins = [p for p in (work / "build").rglob("*") if p.is_file() and os.access(p, os.X_OK)]
                if not bins:
                    return RipgrepGradeResult(False, 0, 1, None, reqs + [{"id": "TRUSS.native_build", "mandatory": True, "passed": False, "detail": "Built binary not found", "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                cmd = [str(bins[0])]
            elif (candidate_dir / "main.rs").exists():
                rustc = _find_rustc()
                if not rustc:
                    return RipgrepGradeResult(False, 0, 1, None, [{"id": "RG.rustc", "mandatory": True, "passed": False, "detail": "rustc missing", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                out_bin = Path(tmp) / "rg_glob"
                p = subprocess.run([rustc, "-O", str(candidate_dir / "main.rs"), "-o", str(out_bin)], capture_output=True, text=True, timeout=60)
                if p.returncode != 0:
                    return RipgrepGradeResult(False, 0, 1, None, [{"id": "RG.compile", "mandatory": True, "passed": False, "detail": p.stderr.strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                cmd = [str(out_bin)]
            elif (candidate_dir / "ripgrep_glob.py").exists():
                cmd = [sys.executable, str(candidate_dir / "ripgrep_glob.py")]
            else:
                return RipgrepGradeResult(False, 0, 1, None, [{"id": "RG.missing", "mandatory": True, "passed": False, "detail": "Missing package.truss, main.rs, or ripgrep_glob.py", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})

            for case in _hidden_cases(milestone_id):
                c0 = time.perf_counter()
                stdin_text = "\n".join(json.dumps(req) for req, _ in case["steps"]) + "\n"
                try:
                    proc = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=15)
                    ms = round((time.perf_counter() - c0) * 1000.0, 2)
                    if proc.returncode != 0:
                        reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": f"rc={proc.returncode} {proc.stderr.strip()[:200]}", "elapsed_ms": ms})
                        continue
                    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
                    if len(lines) != len(case["steps"]):
                        reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": f"Expected {len(case['steps'])} lines, got {len(lines)}", "elapsed_ms": ms})
                        continue
                    ok = True
                    detail = "ok"
                    for idx, ((_, expected), raw) in enumerate(zip(case["steps"], lines)):
                        got = json.loads(raw)
                        for k, v in expected.items():
                            if got.get(k) != v:
                                ok = False
                                detail = f"Step {idx} key '{k}': expected {v}, got {got.get(k)}"
                                break
                        if not ok:
                            break
                    reqs.append({"id": case["id"], "mandatory": True, "passed": ok, "detail": detail, "elapsed_ms": ms})
                except Exception as exc:
                    reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": str(exc), "elapsed_ms": 0.0})

        mandatory = [r for r in reqs if r["mandatory"]]
        mp = sum(1 for r in mandatory if r["passed"])
        return RipgrepGradeResult(
            passed=(mp == len(mandatory) and len(mandatory) > 0),
            mandatory_passed=mp,
            mandatory_total=len(mandatory),
            migration_passed=None,
            requirements=reqs,
            performance={"total_eval_seconds": round(time.perf_counter() - t0, 4)},
        )
