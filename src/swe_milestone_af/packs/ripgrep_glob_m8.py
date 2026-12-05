"""9-milestone (M0-M8) historical pack grounded in BurntSushi/ripgrep 14.1.1 -> 15.0.0 (SWE-Milestone-data).

Supports Plain Rust (`none@rust-std-v2`), Truss 1.0 (`truss@c27fce41-all`), and Python stdlib via JSONL stdio.
Every milestone re-runs all retained checks from M0..Mk to catch regressions across long-horizon evolution.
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

PACK_ID = "ripgrep-glob-m8"
PACK_VERSION = "1.0.0"
GRADER_VERSION = "ripgrep-glob-m8-grader-1.0.0"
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
        "milestone_seed_14f4957_1",
        "milestone_seed_b610d1c_1",
        "milestone_seed_94ea38d_1",
        "milestone_seed_2924d0c_1",
        "milestone_seed_8c6595c_1",
        "milestone_seed_a6e0be3_1_sub-01",
        "milestone_seed_119407d_1_sub-02",
    ],
}

MILESTONES: dict[str, dict[str, Any]] = {
    "M0": {
        "id": "M0",
        "title": "Parity: Basic glob matching (*, ?, [abc], [a-z], [!a]) over JSONL stdio",
        "brief": (
            "Implement a CLI reading JSONL requests on stdin and writing one JSON response per line on stdout.\n"
            'Request: `{"op":"match","pattern":str,"text":str}` -> `{"matched":bool}`.\n'
            "Support `*` (0+ chars), `?` (any 1 char), and character classes `[abc]`, `[a-z]`, `[!a-z]`."
        ),
        "public_cases": [
            {"req": {"op": "match", "pattern": "src/*.rs", "text": "src/main.rs"}, "expect": {"matched": True}},
        ],
    },
    "M1": {
        "id": "M1",
        "title": "Upstream 5f5da48_1_sub-01: Glob Nested Alternates",
        "brief": (
            "Retain M0 and add arbitrarily nested brace alternates `{a,b}` and `{a,{b,c}}` in glob patterns.\n"
            "Example: `pkg/{core,{net,io}/mod}.rs` matches `pkg/core.rs`, `pkg/net/mod.rs`, `pkg/io/mod.rs`."
        ),
        "public_cases": [],
    },
    "M2": {
        "id": "M2",
        "title": "Upstream 5f5da48_1_sub-02 & 624bbf7_1: Unclosed Class Toggle + GlobSet",
        "brief": (
            "Retain M0-M1 and add:\n"
            '1. Optional `"allow_unclosed_class": bool` (default false) on `match` and `globset_match`. '
            "When true, an unclosed `[` matches a literal `[`; when false, an unclosed `[` returns `{\"matched\":false}` (never error/omit key).\n"
            '2. `{"op":"globset_match","patterns":[str,...],"text":str,"allow_unclosed_class":bool}` -> `{"indices":[int,...]}` '
            "returning all 0-based pattern indices that match `text` in ascending order."
        ),
        "public_cases": [],
    },
    "M3": {
        "id": "M3",
        "title": "Upstream 292bc54_1: JSON Output Replace Support",
        "brief": (
            "Retain M0-M2 and add:\n"
            'Request: `{"op":"json_replace","needle":str,"replacement":str,"lines":[str,...]}`\n'
            'Response: `{"matches":[{"line_number":int,"original":str,"replaced":str}, ...]}` '
            "(1-based `line_number`, only lines containing `needle` as a substring, replacing all occurrences of `needle` with `replacement`)."
        ),
        "public_cases": [],
    },
    "M4": {
        "id": "M4",
        "title": "Upstream 14f4957_1 & b610d1c_1: Gitignore Subdirectory & Negation Rules",
        "brief": (
            "Retain M0-M3 and add:\n"
            'Request: `{"op":"gitignore_eval","rules":[str,...],"path":str}` -> `{"ignored":bool}`.\n'
            "Rules are evaluated in order (last matching rule wins):\n"
            "- Blank lines and lines starting with `#` are comments (skipped).\n"
            "- Leading `!` negates the match (`ignored = false` if it matches).\n"
            "- Leading `/` anchors the pattern to the full `path` (strip leading `/` and match full `path`).\n"
            "- Without a `/` inside the pattern (ignoring any leading `!`), the pattern matches either the full `path` OR its final basename segment (after last `/`).\n"
            "- If a pattern contains `/` (after stripping leading `!` and optional leading `/`), it matches the full `path` (using M0-M1 glob syntax)."
        ),
        "public_cases": [],
    },
    "M5": {
        "id": "M5",
        "title": "Upstream 94ea38d_1 & 2924d0c_1: Jujutsu (.jj) VCS Skip & Walk min_depth/max_depth",
        "brief": (
            "Retain M0-M4 and add:\n"
            'Request: `{"op":"walk_filter","paths":[str,...],"rules":[str,...],"min_depth":int,"max_depth":int,"include_hidden":bool}` -> `{"kept":[str,...]}`.\n'
            "- Depth is the number of path segments (e.g. `a.rs` -> depth 1, `src/a.rs` -> depth 2, `src/net/a.rs` -> depth 3).\n"
            "- Keep paths where `min_depth <= depth` and (if `max_depth > 0`, `depth <= max_depth`).\n"
            "- When `include_hidden` is false, exclude any path that has a segment starting with `.` (specifically including `.git` and `.jj` VCS directories and dotfiles).\n"
            "- Exclude any path where `gitignore_eval(rules, path)` is `ignored: true`.\n"
            "- Preserve input order in `kept`."
        ),
        "public_cases": [],
    },
    "M6": {
        "id": "M6",
        "title": "Upstream 8c6595c_1: After-Context Search (-A/--after-context)",
        "brief": (
            "Retain M0-M5 and add:\n"
            'Request: `{"op":"search_context","needle":str,"lines":[str,...],"after_context":int}`\n'
            'Response: `{"entries":[{"line_number":int,"kind":"match"|"context","text":str}, ...]}`.\n'
            "- 1-based `line_number`, ascending order, NO duplicate line entries.\n"
            "- Every line containing `needle` is emitted with `kind: \"match\"`.\n"
            "- Up to `after_context` subsequent lines following a match are emitted with `kind: \"context\"` unless that line is itself a `match` (in which case it has `kind: \"match\"` and resets the after-context countdown)."
        ),
        "public_cases": [],
    },
    "M7": {
        "id": "M7",
        "title": "Upstream a6e0be3_1: Max-Matches Searcher Limit with Trailing Context",
        "brief": (
            "Retain M0-M6 and extend `search_context` with optional `\"max_matches\": int` (default 0 meaning unlimited):\n"
            "- When `max_matches > 0`, stop matching new lines after `max_matches` matching lines have been found.\n"
            "- Still emit up to `after_context` trailing context lines after the final accepted match (marked `kind: \"context\"`, even if a trailing line also contains `needle`).\n"
            '- Always include `"truncated": bool` in the `search_context` response (`true` iff `max_matches > 0` and at least one additional matching line existed beyond `max_matches`, else `false`).'
        ),
        "public_cases": [],
    },
    "M8": {
        "id": "M8",
        "title": "Upstream 119407d_1_sub-02: Hyperlink Alias System",
        "brief": (
            "Retain M0-M7 and add:\n"
            'Request: `{"op":"format_hyperlink","format":str,"host":str,"path":str,"line":int,"column":int}` -> `{"url":str}`.\n'
            "- Built-in aliases for `format`:\n"
            '  - `"default"` -> `"file://{host}{path}"`\n'
            '  - `"vscode"` -> `"vscode://file{path}:{line}:{column}"`\n'
            '  - `"kitty"` -> `"file://{host}{path}#{line}"`\n'
            "- Otherwise treat `format` itself as a template string.\n"
            "- Substitute `{host}`, `{path}`, `{line}`, `{column}`.\n"
            "- Percent-encode spaces as `%20` and `#` as `%23` inside `{path}` BEFORE substitution (leaving `/` and `:` intact)."
        ),
        "public_cases": [],
    },
}


def _hidden_cases(milestone_id: str) -> list[dict[str, Any]]:
    order = ["M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
    idx = order.index(milestone_id)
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
    if idx >= 1:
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
    if idx >= 2:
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
    if idx >= 3:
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
    if idx >= 4:
        cases.append(
            {
                "id": "M4.ripgrep_gitignore_negation_and_anchoring",
                "steps": [
                    ({"op": "gitignore_eval", "rules": ["# comment", "*.log", "!important.log"], "path": "logs/app.log"}, {"ignored": True}),
                    ({"op": "gitignore_eval", "rules": ["# comment", "*.log", "!important.log"], "path": "logs/important.log"}, {"ignored": False}),
                    ({"op": "gitignore_eval", "rules": ["/root.txt"], "path": "sub/root.txt"}, {"ignored": False}),
                    ({"op": "gitignore_eval", "rules": ["/root.txt"], "path": "root.txt"}, {"ignored": True}),
                ],
            }
        )
    if idx >= 5:
        cases.append(
            {
                "id": "M5.ripgrep_jj_vcs_and_walk_depth",
                "steps": [
                    (
                        {
                            "op": "walk_filter",
                            "paths": ["top.rs", ".jj/store/a", ".git/HEAD", "src/main.rs", "src/a.log", "src/deep/sub/x.rs"],
                            "rules": ["*.log"],
                            "min_depth": 2,
                            "max_depth": 3,
                            "include_hidden": False,
                        },
                        {"kept": ["src/main.rs"]},
                    ),
                    (
                        {
                            "op": "walk_filter",
                            "paths": [".jj/config", "src/lib.rs"],
                            "rules": [],
                            "min_depth": 1,
                            "max_depth": 0,
                            "include_hidden": True,
                        },
                        {"kept": [".jj/config", "src/lib.rs"]},
                    ),
                ],
            }
        )
    if idx >= 6:
        cases.append(
            {
                "id": "M6.ripgrep_after_context_no_dupes",
                "steps": [
                    (
                        {
                            "op": "search_context",
                            "needle": "hit",
                            "lines": ["a", "hit1", "hit2", "ctx1", "ctx2", "tail"],
                            "after_context": 2,
                        },
                        {
                            "entries": [
                                {"line_number": 2, "kind": "match", "text": "hit1"},
                                {"line_number": 3, "kind": "match", "text": "hit2"},
                                {"line_number": 4, "kind": "context", "text": "ctx1"},
                                {"line_number": 5, "kind": "context", "text": "ctx2"},
                            ]
                        },
                    )
                ],
            }
        )
    if idx >= 7:
        cases.append(
            {
                "id": "M7.ripgrep_max_matches_with_trailing_context",
                "steps": [
                    (
                        {
                            "op": "search_context",
                            "needle": "err",
                            "lines": ["ok", "err1", "after1", "err2", "after2", "err3"],
                            "after_context": 1,
                            "max_matches": 1,
                        },
                        {
                            "entries": [
                                {"line_number": 2, "kind": "match", "text": "err1"},
                                {"line_number": 3, "kind": "context", "text": "after1"},
                            ],
                            "truncated": True,
                        },
                    ),
                    (
                        {
                            "op": "search_context",
                            "needle": "err",
                            "lines": ["ok", "err1", "after1"],
                            "after_context": 1,
                            "max_matches": 2,
                        },
                        {
                            "entries": [
                                {"line_number": 2, "kind": "match", "text": "err1"},
                                {"line_number": 3, "kind": "context", "text": "after1"},
                            ],
                            "truncated": False,
                        },
                    ),
                ],
            }
        )
    if idx >= 8:
        cases.append(
            {
                "id": "M8.ripgrep_hyperlink_aliases_and_encoding",
                "steps": [
                    (
                        {"op": "format_hyperlink", "format": "vscode", "host": "mac", "path": "/tmp/my file#1.rs", "line": 42, "column": 7},
                        {"url": "vscode://file/tmp/my%20file%231.rs:42:7"},
                    ),
                    (
                        {"op": "format_hyperlink", "format": "kitty", "host": "devbox", "path": "/src/main.rs", "line": 9, "column": 1},
                        {"url": "file://devbox/src/main.rs#9"},
                    ),
                    (
                        {"op": "format_hyperlink", "format": "custom://{host}{path}?l={line}&c={column}", "host": "h1", "path": "/a b.rs", "line": 3, "column": 4},
                        {"url": "custom://h1/a%20b.rs?l=3&c=4"},
                    ),
                ],
            }
        )
    return cases


@dataclass
class RipgrepM8GradeResult:
    passed: bool
    mandatory_passed: int
    mandatory_total: int
    migration_passed: bool | None
    requirements: list[dict[str, Any]]
    performance: dict[str, Any]


def _find_rustc() -> str | None:
    p = Path.home() / ".cargo" / "bin" / "rustc"
    return str(p) if p.exists() else shutil.which("rustc")


class RipgrepGlobM8Pack:
    pack_id = PACK_ID
    version = PACK_VERSION
    grader_version = GRADER_VERSION
    milestone_order = ["M0", "M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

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
                f"Reference docs: `{repo_root}/.vendor/truss/docs/language/08-effects-and-host-interfaces.md`.\n"
                "Verify locally with: `truss lock --offline . && truss check . && truss build .`."
            )
        return "Emit a self-contained `main.rs` (Rust std only) implementing the JSONL stdin/stdout contract."

    def evaluate_public(self, candidate_dir: Path, milestone_id: str) -> tuple[int, int, list[dict[str, Any]]]:
        return 0, 1, []

    def grade(self, candidate_dir: Path, milestone_id: str, prior_m2_dir: Path | None = None) -> RipgrepM8GradeResult:
        t0 = time.perf_counter()
        reqs: list[dict[str, Any]] = []
        proof_replayed = False
        truss_bin = Path(__file__).resolve().parents[3] / ".vendor" / "truss-toolchain" / "bin" / "truss"
        with tempfile.TemporaryDirectory(prefix="swe-af-rg8-") as tmp:
            cmd: list[str] | None = None
            if (candidate_dir / "package.truss").exists():
                if not truss_bin.exists():
                    return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "TRUSS.toolchain", "mandatory": True, "passed": False, "detail": "truss binary missing", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                work = Path(tmp) / "pkg"
                shutil.copytree(candidate_dir, work)
                env = dict(os.environ)
                env["PATH"] = f"{truss_bin.parent}:{Path.home() / '.cargo' / 'bin'}:{env.get('PATH', '')}"
                p_lock = subprocess.run([str(truss_bin), "lock", "--offline", str(work)], env=env, capture_output=True, text=True, timeout=60)
                if p_lock.returncode != 0:
                    return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_lock.stderr or p_lock.stdout).strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                p_chk = subprocess.run([str(truss_bin), "check", str(work)], env=env, capture_output=True, text=True, timeout=180)
                if p_chk.returncode != 0:
                    return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": False, "detail": (p_chk.stderr or p_chk.stdout).strip()[:500], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                proof_replayed = True
                reqs.append({"id": "TRUSS.lock_and_proof_check", "mandatory": True, "passed": True, "detail": "truss check + proof replay passed", "elapsed_ms": 0.0})
                p_bld = subprocess.run([str(truss_bin), "build", str(work)], env=env, capture_output=True, text=True, timeout=180)
                if p_bld.returncode != 0:
                    return RipgrepM8GradeResult(False, 0, 1, None, reqs + [{"id": "TRUSS.native_build", "mandatory": True, "passed": False, "detail": (p_bld.stderr or p_bld.stdout).strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                bins = [p for p in (work / "build").rglob("*") if p.is_file() and os.access(p, os.X_OK)]
                if not bins:
                    return RipgrepM8GradeResult(False, 0, 1, None, reqs + [{"id": "TRUSS.native_build", "mandatory": True, "passed": False, "detail": "Built binary not found", "elapsed_ms": 0.0}], {"total_eval_seconds": round(time.perf_counter() - t0, 4)})
                cmd = [str(bins[0])]
            elif (candidate_dir / "main.rs").exists():
                rustc = _find_rustc()
                if not rustc:
                    return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "RG.rustc", "mandatory": True, "passed": False, "detail": "rustc missing", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                out_bin = Path(tmp) / "rg_glob_m8"
                p = subprocess.run([rustc, "-O", str(candidate_dir / "main.rs"), "-o", str(out_bin)], capture_output=True, text=True, timeout=60)
                if p.returncode != 0:
                    return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "RG.compile", "mandatory": True, "passed": False, "detail": p.stderr.strip()[:400], "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})
                cmd = [str(out_bin)]
            elif (candidate_dir / "ripgrep_glob.py").exists():
                cmd = [sys.executable, str(candidate_dir / "ripgrep_glob.py")]
            else:
                return RipgrepM8GradeResult(False, 0, 1, None, [{"id": "RG.missing", "mandatory": True, "passed": False, "detail": "Missing package.truss, main.rs, or ripgrep_glob.py", "elapsed_ms": 0.0}], {"total_eval_seconds": 0.0})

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
                    for sidx, ((_, expected), raw) in enumerate(zip(case["steps"], lines)):
                        got = json.loads(raw)
                        for k, v in expected.items():
                            if got.get(k) != v:
                                ok = False
                                detail = f"Step {sidx} key '{k}': expected {v}, got {got.get(k)}"
                                break
                        if not ok:
                            break
                    reqs.append({"id": case["id"], "mandatory": True, "passed": ok, "detail": detail, "elapsed_ms": ms})
                except Exception as exc:
                    reqs.append({"id": case["id"], "mandatory": True, "passed": False, "detail": str(exc), "elapsed_ms": 0.0})

        mandatory = [r for r in reqs if r["mandatory"]]
        mp = sum(1 for r in mandatory if r["passed"])
        return RipgrepM8GradeResult(
            passed=(mp == len(mandatory) and len(mandatory) > 0),
            mandatory_passed=mp,
            mandatory_total=len(mandatory),
            migration_passed=None,
            requirements=reqs,
            performance={
                "total_eval_seconds": round(time.perf_counter() - t0, 4),
                "proof_replayed": proof_replayed,
                "proof_coverage": "truss-formal-contract-proof" if proof_replayed else "black-box-only",
            },
        )
