"""Truss Sort functional/proof task pack: compares plain Rust (`none@rust-std`) vs. pinned Truss (`truss@c27fce41`)."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..hashing import sha256_json

PACK_ID = "truss-sort"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "truss-sort-grader-1.0.0"

REPO_ROOT = Path(__file__).resolve().parents[3]
TRUSS_BIN = REPO_ROOT / ".vendor" / "truss-toolchain" / "bin" / "truss"


def _find_rustc() -> str | None:
    p = Path.home() / ".cargo" / "bin" / "rustc"
    if p.exists():
        return str(p)
    return shutil.which("rustc")


MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Parity: Sort (key, payload) pairs with duplicates",
        "brief": (
            "Build a CLI program reading lines of `<key> <payload>` (two unsigned 64-bit decimal integers separated by a space) "
            "from stdin until EOF, and writing the pairs to stdout sorted in non-decreasing order of `key`.\n"
            "Invariants:\n"
            "1. Output has the exact same multiset of `(key, payload)` pairs as input (including duplicate keys and duplicate pairs).\n"
            "2. Output keys are non-decreasing (`keys[i] <= keys[i+1]`).\n"
            "3. Handle up to 256 pairs per invocation, empty input (0 lines -> 0 lines), and single-pair input."
        ),
        "public_cases": [
            {"stdin": "9 90\n4 41\n4 42\n0 0\n", "expected_keys": [0, 4, 4, 9]},
        ],
    },
    "M1": {
        "id": "M1",
        "title": "Edge cases & large 64-bit keys",
        "brief": (
            "Retain M0 behavior and handle all edge cases cleanly: empty input, single element, already sorted, "
            "strictly descending, all-identical keys with distinct payloads, and full 64-bit unsigned keys up to 18446744073709551615."
        ),
        "public_cases": [],
    },
}


HIDDEN_CASES: dict[str, list[dict[str, Any]]] = {
    "M0": [
        {
            "id": "M0.sort_duplicates_multiset",
            "pairs": [(9, 90), (4, 41), (4, 42), (0, 10), (7, 77), (4, 43), (2, 20)],
        },
        {
            "id": "M0.sort_empty_and_single",
            "pairs": [(42, 999)],
        },
    ],
    "M1": [
        {
            "id": "M1.sort_empty_input",
            "pairs": [],
        },
        {
            "id": "M1.sort_reverse_and_u64_max",
            "pairs": [
                (18446744073709551615, 1),
                (1000000000000, 2),
                (500, 3),
                (500, 4),
                (0, 5),
                (18446744073709551615, 6),
            ],
        },
    ],
}


@dataclass
class SortGradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


def _parse_pairs(stdout: str) -> list[tuple[int, int]] | None:
    out: list[tuple[int, int]] = []
    for line in stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        parts = s.split()
        if len(parts) != 2:
            return None
        try:
            out.append((int(parts[0]), int(parts[1])))
        except ValueError:
            return None
    return out


def _check_sorted_multiset(inp: list[tuple[int, int]], out: list[tuple[int, int]] | None) -> tuple[bool, str]:
    if out is None:
        return False, "Malformed stdout (expected '<u64> <u64>' per line)"
    if Counter(out) != Counter(inp):
        return False, f"Multiset mismatch: expected {len(inp)} pairs, got {len(out)}"
    for i in range(len(out) - 1):
        if out[i][0] > out[i + 1][0]:
            return False, f"Not sorted at index {i}: {out[i][0]} > {out[i + 1][0]}"
    return True, "ok"


class TrussSortPack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1"]

    def pack_digest(self) -> str:
        return sha256_json({"pack_id": PACK_ID, "version": PACK_VERSION, "milestones": MILESTONES})

    def grader_digest(self) -> str:
        return sha256_json({"grader_version": GRADER_VERSION, "cases": HIDDEN_CASES})

    def summary(self) -> dict[str, Any]:
        return {
            "pack_id": self.pack_id,
            "version": self.version,
            "grader_version": self.grader_version,
            "pack_digest": self.pack_digest(),
            "grader_digest": self.grader_digest(),
            "milestones": self.milestone_order,
            "provenance": {
                "classification": "newly-authored-proof-track",
                "upstream_reference": "finiteloop/truss library/collections/sort",
                "interface": "native-cli-stdio + independent-proof-replay",
            },
        }

    def check_prerequisites(self) -> tuple[bool, str]:
        if not _find_rustc():
            return False, "rustc not found"
        if not TRUSS_BIN.exists():
            return False, f"truss binary not found at {TRUSS_BIN}"
        return True, "ok"

    def milestone_brief(self, milestone_id: str) -> dict[str, Any]:
        return MILESTONES[milestone_id]

    def m0_fixed_transcript(self) -> list[dict[str, Any]]:
        return []

    def framework_prompt_hint(self, framework_key: str) -> str:
        if framework_key == "truss":
            return (
                "## Pinned Truss 1.0.0 Target Instructions\n"
                "Emit a valid Truss package with `package.truss` and `main.truss`.\n"
                "Use the formally verified stdlib `Sort` contract from `truss/collections/sort`:\n"
                "```file:package.truss\n"
                'package "sort-pairs" {\n'
                '    requires Sort from "truss/collections/sort" version "1.0.0"\n'
                '    bind Sort to provider "truss/collections/sort/inline" version "1.0.0"\n'
                "}\n"
                "```\n"
                "Truss language reminders:\n"
                "- Entry point: `function main() -> UInt8 imports S = Sort effects { read_stdin, write_stdout } { ... 0 }`\n"
                "- Built-in byte I/O: `read_byte() -> UInt16` (returns `256` on EOF) and `write_byte(b: UInt8)`.\n"
                "- Fixed arrays: `let mutable keys: [UInt64; 256] = [0; 256]` and `S.sort_ordered_word_pairs<UInt64>(&mutable payloads[0..count], &mutable keys[0..count])`.\n"
                "- Every loop needs termination / bounds respected by `truss check` (e.g. bounded `while` with `decreases` or `for i in 0..count`).\n"
                f"- You can inspect working Truss examples in `{REPO_ROOT}/.vendor/truss/library/collections/sort/tests/ordered-pairs/main.truss` and `{REPO_ROOT}/.vendor/truss/docs/language/08-effects-and-host-interfaces.md`.\n"
                "- To verify locally, run: `truss lock --offline . && truss check . && truss build .`.\n"
                "- The grader runs `truss lock --offline .`, `truss check .` (replaying formal proofs!), `truss build .`, and executes the compiled native binary."
            )
        return (
            "## Plain Rust Platform Baseline (framework=none)\n"
            "Emit a single self-contained `main.rs` using only the Rust standard library (`std`). "
            "The grader compiles it with `rustc -O main.rs -o sort_pairs` and runs black-box tests."
        )

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, []

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> SortGradeResult:
        t0 = time.perf_counter()
        reqs: list[dict[str, Any]] = []
        is_truss = (candidate_dir / "package.truss").exists()
        is_rust = (candidate_dir / "main.rs").exists()

        with tempfile.TemporaryDirectory(prefix="swe-af-sort-build-") as tmp:
            work = Path(tmp) / "pkg"
            shutil.copytree(candidate_dir, work)
            binary: Path | None = None
            proof_replayed = False

            if is_truss:
                if not TRUSS_BIN.exists():
                    return SortGradeResult(
                        False, 0, 1, None,
                        [{"id": "TRUSS.toolchain", "mandatory": True, "passed": False, "detail": "truss binary missing", "elapsed_ms": 0.0}],
                        {"total_eval_seconds": 0.0, "proof_coverage": "unavailable"},
                    )
                env = dict(os.environ)
                env["PATH"] = f"{TRUSS_BIN.parent}:{Path.home() / '.cargo' / 'bin'}:{env.get('PATH', '')}"
                # 1. Lock offline
                p_lock = subprocess.run([str(TRUSS_BIN), "lock", "--offline", str(work)], env=env, capture_output=True, text=True, timeout=60)
                if p_lock.returncode != 0:
                    reqs.append({"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_lock.stderr or p_lock.stdout).strip()[:400], "elapsed_ms": 0.0})
                else:
                    # 2. Independent proof & contract check
                    c0 = time.perf_counter()
                    p_chk = subprocess.run([str(TRUSS_BIN), "check", str(work)], env=env, capture_output=True, text=True, timeout=120)
                    c_ms = round((time.perf_counter() - c0) * 1000.0, 2)
                    if p_chk.returncode != 0:
                        reqs.append({"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_chk.stderr or p_chk.stdout).strip()[:500], "elapsed_ms": c_ms})
                    else:
                        proof_replayed = True
                        reqs.append({"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": True, "detail": "truss check + stdlib proof replay passed", "elapsed_ms": c_ms})
                        # 3. Build native executable
                        b0 = time.perf_counter()
                        p_bld = subprocess.run([str(TRUSS_BIN), "build", str(work)], env=env, capture_output=True, text=True, timeout=120)
                        b_ms = round((time.perf_counter() - b0) * 1000.0, 2)
                        if p_bld.returncode != 0:
                            reqs.append({"id": "TRUSS.native_build", "mandatory": True, "passed": False, "detail": (p_bld.stderr or p_bld.stdout).strip()[:500], "elapsed_ms": b_ms})
                        else:
                            reqs.append({"id": "TRUSS.native_build", "mandatory": True, "passed": True, "detail": "ok", "elapsed_ms": b_ms})
                            # Locate built binary under work/build/<target>/
                            bins = [p for p in (work / "build").rglob("*") if p.is_file() and os.access(p, os.X_OK)]
                            binary = bins[0] if bins else None
            elif is_rust:
                rustc = _find_rustc()
                assert rustc
                out_bin = work / "sort_pairs"
                b0 = time.perf_counter()
                p_bld = subprocess.run([rustc, "-O", str(work / "main.rs"), "-o", str(out_bin)], capture_output=True, text=True, timeout=60)
                b_ms = round((time.perf_counter() - b0) * 1000.0, 2)
                if p_bld.returncode != 0:
                    reqs.append({"id": "RUST.compile", "mandatory": True, "passed": False, "detail": (p_bld.stderr or p_bld.stdout).strip()[:500], "elapsed_ms": b_ms})
                else:
                    reqs.append({"id": "RUST.compile", "mandatory": True, "passed": True, "detail": "ok (no formal proof; black-box tests only)", "elapsed_ms": b_ms})
                    binary = out_bin
            else:
                reqs.append({"id": "SORT.source_missing", "mandatory": True, "passed": False, "detail": "Missing main.rs (Rust) or package.truss (Truss)", "elapsed_ms": 0.0})

            if binary and binary.exists():
                active_ms = self.milestone_order[: self.milestone_order.index(milestone_id) + 1]
                for ms in active_ms:
                    for case in HIDDEN_CASES[ms]:
                        stdin_text = "".join(f"{k} {v}\n" for k, v in case["pairs"])
                        s0 = time.perf_counter()
                        try:
                            proc = subprocess.run([str(binary)], input=stdin_text, capture_output=True, text=True, timeout=10)
                            s_ms = round((time.perf_counter() - s0) * 1000.0, 2)
                            if proc.returncode != 0:
                                reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": f"rc={proc.returncode} {proc.stderr.strip()[:200]}", "elapsed_ms": s_ms})
                            else:
                                ok, detail = _check_sorted_multiset(case["pairs"], _parse_pairs(proc.stdout))
                                reqs.append({"id": case["id"], "mandatory": True, "passed": ok, "detail": detail, "elapsed_ms": s_ms})
                        except subprocess.TimeoutExpired:
                            reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": "Timed out", "elapsed_ms": 10000.0})

        mandatory = [r for r in reqs if r["mandatory"]]
        m_passed = sum(1 for r in mandatory if r["passed"])
        return SortGradeResult(
            passed=(m_passed == len(mandatory) and len(mandatory) > 0 and binary is not None),
            mandatory_passed=m_passed,
            mandatory_total=len(mandatory),
            migration_passed=None,
            requirements=reqs,
            performance={
                "total_eval_seconds": round(time.perf_counter() - t0, 4),
                "proof_replayed": proof_replayed,
                "proof_coverage": "truss-formal-contract-proof" if proof_replayed else "black-box-only",
            },
        )
