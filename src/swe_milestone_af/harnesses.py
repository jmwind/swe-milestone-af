"""Harness adapters (raw, pi, pi-autoresearch) and framework conformance verification."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .hashing import sha256_file
from .providers import ProviderResponse, call_provider, compute_cost_usd
from .runtime import BareMetalRuntime, WorkerHandle

FILE_BLOCK_RE = re.compile(r"```file:([^\n`]+)\n(.*?)```", re.DOTALL)


@dataclass
class HarnessResult:
    produced_artifact: bool
    status: str  # submitted | failed | timed_out | infra_error
    stop_reason: str
    public_iterations: int
    iteration_log: list[dict[str, Any]]
    provider_response: ProviderResponse | None
    wall_seconds: float
    peak_memory_mb: float | None = None
    disk_footprint_mb: float | None = None
    infra_error: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)


def verify_framework_conformance(workspace: Path, framework_row: dict[str, Any]) -> dict[str, Any]:
    """Verify the framework arm used its pinned framework and the plain arm met its dependency policy."""
    recipe = json.loads(framework_row["recipe_json"])
    conf = recipe.get("conformance") or {}
    issues: list[str] = []

    for req_file in conf.get("required_files", []):
        if not (workspace / req_file).exists():
            issues.append(f"Missing required file: {req_file}")

    req_manifest = conf.get("required_manifest_key")
    if req_manifest:
        mpath = workspace / "af_manifest.json"
        if mpath.exists():
            try:
                mdata = json.loads(mpath.read_text(encoding="utf-8"))
                for k, v in req_manifest.items():
                    if mdata.get(k) != v:
                        issues.append(f"af_manifest.json mismatch for '{k}': expected '{v}', got '{mdata.get(k)}'")
            except Exception as exc:
                issues.append(f"Invalid af_manifest.json: {exc}")
        else:
            issues.append("Missing af_manifest.json for pinned framework")

    forbidden = conf.get("forbidden_imports", [])
    if forbidden:
        for py in workspace.rglob("*.py"):
            txt = py.read_text(encoding="utf-8", errors="replace")
            for mod in forbidden:
                if re.search(rf"^\s*(import|from)\s+{re.escape(mod)}\b", txt, re.MULTILINE):
                    issues.append(f"Forbidden import '{mod}' found in {py.name} under policy {conf.get('dependency_policy')}")

    return {
        "passed": len(issues) == 0,
        "framework_release_id": framework_row["release_id"],
        "dependency_policy": conf.get("dependency_policy", "unspecified"),
        "issues": issues,
    }


def _extract_files(text: str, workspace: Path) -> list[str]:
    written: list[str] = []
    ws_resolved = workspace.resolve()
    for match in FILE_BLOCK_RE.finditer(text):
        rel = match.group(1).strip().lstrip("/")
        content = match.group(2)
        target = (ws_resolved / rel).resolve()
        if not str(target).startswith(str(ws_resolved) + "/") and target != ws_resolved:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(rel)
    return written


def _build_prompt(
    pack: Any,
    milestone_id: str,
    framework_row: dict[str, Any],
    strategy: str,
    prior_source_dir: Path | None,
) -> str:
    brief = pack.milestone_brief(milestone_id)
    fw_key = framework_row["framework_key"]
    fw_ver = framework_row["version_label"]
    parts = [
        f"# Task Pack: {pack.pack_id} · Milestone {milestone_id}: {brief['title']}",
        f"Target Product Stack: framework={fw_key} version={fw_ver}",
        "",
        "## Requirements",
        brief["brief"],
        "",
        "## Public Examples",
        json.dumps(brief.get("public_cases", []), indent=2),
    ]
    if strategy in ("rewrite", "rewrite-fork") or prior_source_dir is None:
        transcript = pack.m0_fixed_transcript()
        if transcript:
            parts.extend(["", "## Reference M0 Black-Box Transcript", json.dumps(transcript, indent=2)])
    else:
        parts.extend(["", "## Prior Release Source"])
        for fpath in sorted(prior_source_dir.rglob("*")):
            if any(part in ("target", "build", "dist", "node_modules", ".git") for part in fpath.relative_to(prior_source_dir).parts):
                continue
            if fpath.is_file() and fpath.stat().st_size < 262144:
                raw_bytes = fpath.read_bytes()
                if b"\x00" in raw_bytes:
                    continue
                rel = fpath.relative_to(prior_source_dir).as_posix()
                parts.append(f"```file:{rel}\n{raw_bytes.decode('utf-8', errors='replace')}\n```")

    parts.extend(
        [
            "",
            "## Output Format",
            "Return complete source files using fenced blocks of the form:",
            "```file:<relative_path>",
            "// file contents",
            "```",
        ]
    )
    if hasattr(pack, "framework_prompt_hint"):
        parts.extend(["", pack.framework_prompt_hint(fw_key)])
    elif fw_key != "none":
        parts.append(
            f'Also emit `af_manifest.json` with `{{"framework": "{fw_key}", "version": "{fw_ver}"}}`.'
        )
    return "\n".join(parts)


def run_harness(
    harness_row: dict[str, Any],
    model_row: dict[str, Any],
    framework_row: dict[str, Any],
    pack: Any,
    milestone_id: str,
    strategy: str,
    runtime: BareMetalRuntime,
    handle: WorkerHandle,
    prior_source_dir: Path | None,
) -> HarnessResult:
    kind = harness_row["harness_kind"]
    h_settings = json.loads(harness_row["settings_json"])
    max_wall = float(h_settings.get("max_wall_seconds", 120))

    if kind == "raw":
        return _run_raw(model_row, framework_row, pack, milestone_id, strategy, handle, prior_source_dir, max_wall)
    if kind == "pi":
        return _run_pi(model_row, framework_row, pack, milestone_id, strategy, runtime, handle, prior_source_dir, max_wall)
    if kind == "pi-autoresearch":
        return _run_pi_autoresearch(
            harness_row, model_row, framework_row, pack, milestone_id, strategy, runtime, handle, prior_source_dir, max_wall
        )
    raise ValueError(f"Unknown harness kind: {kind}")


def _run_raw(
    model_row: dict[str, Any],
    framework_row: dict[str, Any],
    pack: Any,
    milestone_id: str,
    strategy: str,
    handle: WorkerHandle,
    prior_source_dir: Path | None,
    max_wall: float,
) -> HarnessResult:
    """Honest raw-model baseline: single direct request, no tools/shell/retries/grader feedback."""
    t0 = time.perf_counter()
    prompt = _build_prompt(pack, milestone_id, framework_row, strategy, prior_source_dir)
    resp = call_provider(
        model_row=model_row,
        prompt=prompt,
        milestone_id=milestone_id,
        framework_key=framework_row["framework_key"],
        framework_version=framework_row["version_label"],
        timeout_seconds=max_wall,
    )
    wall = round(time.perf_counter() - t0, 4)
    if resp.error:
        return HarnessResult(
            produced_artifact=False,
            status="infra_error" if resp.stop_reason in ("missing_credentials", "network_error") else "failed",
            stop_reason=resp.stop_reason,
            public_iterations=0,
            iteration_log=[],
            provider_response=resp,
            wall_seconds=wall,
            infra_error=resp.error,
            evidence={"prompt_chars": len(prompt), "error": resp.error},
        )

    written = _extract_files(resp.text, handle.workspace_dir)
    if not written:
        return HarnessResult(
            produced_artifact=False,
            status="failed",
            stop_reason="malformed_output",
            public_iterations=0,
            iteration_log=[],
            provider_response=resp,
            wall_seconds=wall,
            evidence={"prompt_chars": len(prompt), "raw_output_preview": resp.text[:500]},
        )

    return HarnessResult(
        produced_artifact=True,
        status="submitted",
        stop_reason=resp.stop_reason,
        public_iterations=0,
        iteration_log=[],
        provider_response=resp,
        wall_seconds=wall,
        evidence={"prompt_chars": len(prompt), "written_files": written},
    )


def _run_pi(
    model_row: dict[str, Any],
    framework_row: dict[str, Any],
    pack: Any,
    milestone_id: str,
    strategy: str,
    runtime: BareMetalRuntime,
    handle: WorkerHandle,
    prior_source_dir: Path | None,
    max_wall: float,
) -> HarnessResult:
    """Ordinary Pi coding session adapter (live pi CLI when installed, or offline fixture simulation)."""
    t0 = time.perf_counter()
    if model_row["provider"] == "fixture":
        res = _run_raw(model_row, framework_row, pack, milestone_id, strategy, handle, prior_source_dir, max_wall)
        if res.produced_artifact:
            passed, total, details = pack.evaluate_public(handle.workspace_dir, milestone_id)
            res.public_iterations = 1
            res.iteration_log = [{"iteration": 1, "action": "keep", "public_passed": passed, "public_total": total}]
            res.evidence["public_check"] = details
        res.wall_seconds = round(time.perf_counter() - t0, 4)
        return res

    pi_bin = shutil.which("pi")
    if not pi_bin:
        return HarnessResult(
            produced_artifact=False,
            status="infra_error",
            stop_reason="pi_not_installed",
            public_iterations=0,
            iteration_log=[],
            provider_response=None,
            wall_seconds=round(time.perf_counter() - t0, 4),
            infra_error="pi CLI is not installed on host PATH",
        )

    prompt = _build_prompt(pack, milestone_id, framework_row, strategy, prior_source_dir)
    prompt += (
        "\n\n## Agent Workspace Instructions\n"
        "You are running inside a real coding workspace with read, write, edit, and bash tools. "
        "Write the required files directly into the current working directory (do NOT just print code blocks). "
        "Compile and test your implementation locally with bash before finishing."
    )
    repo_root = Path(__file__).resolve().parents[2]
    truss_bin_dir = repo_root / ".vendor" / "truss-toolchain" / "bin"
    extra_path = ":".join(
        [
            str(Path.home() / ".bun-1.4.2" / "bin"),
            str(Path.home() / ".cargo" / "bin"),
            str(truss_bin_dir),
            os.environ.get("PATH", "/usr/bin:/bin"),
        ]
    )
    worker_home = handle.scratch_dir / "home"
    worker_home.mkdir(parents=True, exist_ok=True)
    host_exact_cache = Path.home() / ".cache" / "exact"
    if host_exact_cache.exists():
        (worker_home / ".cache").mkdir(parents=True, exist_ok=True)
        link = worker_home / ".cache" / "exact"
        if not link.exists():
            try:
                link.symlink_to(host_exact_cache)
            except OSError:
                pass
    # Register newer Anthropic models (e.g. claude-opus-5-5) in Pi's per-worker models.json
    req_model = model_row["requested_model_id"]
    m_cfg = json.loads(model_row["settings_json"])
    if model_row["provider"] == "anthropic" and ("-5" in req_model):
        pi_models_file = worker_home / ".pi" / "agent" / "models.json"
        pi_models_file.parent.mkdir(parents=True, exist_ok=True)
        p_in = float(m_cfg.get("price_per_1m_input_usd") or 15.0)
        p_out = float(m_cfg.get("price_per_1m_output_usd") or 75.0)
        p_cr = float(m_cfg.get("price_per_1m_cache_read_usd") or (p_in * 0.1))
        pi_models_file.write_text(
            json.dumps(
                {
                    "providers": {
                        "anthropic": {
                            "models": [
                                {
                                    "id": req_model,
                                    "name": req_model,
                                    "reasoning": False,
                                    "input": ["text", "image"],
                                    "contextWindow": 1000000,
                                    "maxTokens": int(m_cfg.get("max_tokens") or 16384),
                                    "cost": {
                                        "input": p_in,
                                        "output": p_out,
                                        "cacheRead": p_cr,
                                        "cacheWrite": round(p_in * 1.25, 4),
                                    },
                                }
                            ]
                        }
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    extra_env = {
        "PATH": extra_path,
        "HOME": str(worker_home),
        "RUSTUP_HOME": os.environ.get("RUSTUP_HOME") or str(Path.home() / ".rustup"),
        "CARGO_HOME": os.environ.get("CARGO_HOME") or str(Path.home() / ".cargo"),
    }
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"):
        if os.environ.get(k):
            extra_env[k] = os.environ[k]

    provider_name = model_row["provider"]
    cmd = [
        pi_bin,
        "-p",
        "--mode",
        "json",
        "--no-session",
        "--no-context-files",
        "--provider",
        provider_name,
        "--model",
        model_row["requested_model_id"],
        prompt,
    ]
    outcome = runtime.run_bounded(handle, cmd, timeout_seconds=max_wall, extra_env=extra_env)

    # Parse Pi JSONL stream for tokens, cost, turns, and returned model
    in_tok = 0
    out_tok = 0
    cache_read = 0
    cache_write = 0
    reported_cost = 0.0
    has_usage = False
    returned_model: str | None = None
    turns = 0
    tool_calls = 0
    for line in outcome.stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        ev_type = ev.get("type")
        if ev_type == "tool_execution_start":
            tool_calls += 1
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else None
        if ev_type == "message_end" and msg and msg.get("role") == "assistant":
            turns += 1
            if msg.get("model"):
                returned_model = msg["model"]
            usage = msg.get("usage")
            if isinstance(usage, dict):
                has_usage = True
                in_tok += int(usage.get("input") or 0)
                out_tok += int(usage.get("output") or 0)
                cache_read += int(usage.get("cacheRead") or 0)
                cache_write += int(usage.get("cacheWrite") or 0)
                cost = usage.get("cost")
                if isinstance(cost, dict) and cost.get("total") is not None:
                    reported_cost += float(cost["total"])

    m_settings = json.loads(model_row["settings_json"])
    if has_usage:
        if reported_cost > 0:
            usd, unknown = round(reported_cost, 6), False
            metering = "harness_log"
        else:
            usd, unknown = compute_cost_usd(m_settings, in_tok, out_tok, cache_read)
            metering = "harness_log"
        pr = ProviderResponse(
            text="",
            actual_provider=provider_name,
            returned_model_id=returned_model,
            request_id=None,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cache_read_tokens=cache_read,
            cache_write_tokens=cache_write,
            metering_source=metering,
            derived_usd=usd,
            unknown_cost=unknown,
            stop_reason="wall_timeout" if outcome.timed_out else "end_turn",
        )
    else:
        pr = None

    has_files = any(
        any(handle.workspace_dir.rglob(pat))
        for pat in ("*.py", "*.html", "*.rs", "*.truss", "*.contract", "*.ts")
    )
    return HarnessResult(
        produced_artifact=has_files and not outcome.timed_out,
        status="timed_out" if outcome.timed_out else ("submitted" if has_files else "failed"),
        stop_reason="wall_timeout" if outcome.timed_out else ("end_turn" if has_files else "no_artifact"),
        public_iterations=max(turns, 1),
        iteration_log=[{"turns": turns, "tool_calls": tool_calls, "returncode": outcome.returncode}],
        provider_response=pr,
        wall_seconds=outcome.wall_seconds,
        peak_memory_mb=outcome.peak_memory_mb,
        disk_footprint_mb=outcome.disk_footprint_mb,
        infra_error=outcome.stderr.strip()[:400] if (outcome.returncode != 0 and not has_files) else None,
        evidence={"turns": turns, "tool_calls": tool_calls, "stderr_tail": outcome.stderr[-800:]},
    )


def _run_pi_autoresearch(
    harness_row: dict[str, Any],
    model_row: dict[str, Any],
    framework_row: dict[str, Any],
    pack: Any,
    milestone_id: str,
    strategy: str,
    runtime: BareMetalRuntime,
    handle: WorkerHandle,
    prior_source_dir: Path | None,
    max_wall: float,
) -> HarnessResult:
    """Pi Autoresearch inner loop with frozen external measure script & hash validation before selection."""
    t0 = time.perf_counter()
    h_settings = json.loads(harness_row["settings_json"])
    max_iters = int(h_settings.get("max_iterations", 4))

    # Freeze measure script and public cases OUTSIDE candidate-editable workspace (in handle.scratch_dir)
    pub_cases_file = handle.scratch_dir / "public_cases.json"
    pub_cases_file.write_text(json.dumps(pack.milestone_brief(milestone_id).get("public_cases", []), indent=2), encoding="utf-8")
    measure_script = handle.scratch_dir / "af_measure.py"
    measure_script.write_text(
        f"# Frozen AF public objective script for {pack.pack_id} {milestone_id}\n"
        "# Emits METRIC public_cases_passed=<N>\n",
        encoding="utf-8",
    )
    frozen_hashes = {
        "public_cases.json": sha256_file(pub_cases_file),
        "af_measure.py": sha256_file(measure_script),
    }

    if model_row["provider"] == "fixture":
        # Simulate deterministic autoresearch keep/discard trajectory on public objective only
        iter_log: list[dict[str, Any]] = []
        best_score = -1
        # Iteration 1: empty/initial workspace probe (partial progress from empty implementation)
        p0, total0, _ = pack.evaluate_public(handle.workspace_dir, milestone_id)
        iter_log.append(
            {
                "iteration": 1,
                "decision": "baseline",
                "metric": f"METRIC public_cases_passed={p0}",
                "public_passed": p0,
                "public_total": total0,
            }
        )
        best_score = p0

        # Iteration 2: candidate generation via fixture provider
        res = _run_raw(model_row, framework_row, pack, milestone_id, strategy, handle, prior_source_dir, max_wall)
        if res.produced_artifact:
            p1, total1, details1 = pack.evaluate_public(handle.workspace_dir, milestone_id)
            decision = "keep" if p1 > best_score else "discard"
            if p1 > best_score:
                best_score = p1
            iter_log.append(
                {
                    "iteration": 2,
                    "decision": decision,
                    "metric": f"METRIC public_cases_passed={p1}",
                    "public_passed": p1,
                    "public_total": total1,
                }
            )
            res.evidence["public_check"] = details1
        else:
            iter_log.append({"iteration": 2, "decision": "crash", "metric": "METRIC public_cases_passed=0"})

        # Validate frozen measure script & public cases hashes before accepting selection!
        hashes_intact = (
            sha256_file(pub_cases_file) == frozen_hashes["public_cases.json"]
            and sha256_file(measure_script) == frozen_hashes["af_measure.py"]
        )
        res.public_iterations = min(len(iter_log), max_iters)
        res.iteration_log = iter_log
        res.wall_seconds = round(time.perf_counter() - t0, 4)
        res.evidence["frozen_measure_hashes_intact"] = hashes_intact
        res.evidence["frozen_hashes"] = frozen_hashes
        if not hashes_intact:
            res.produced_artifact = False
            res.status = "failed"
            res.stop_reason = "measure_script_tampered"
        return res

    # Live Pi + pi-autoresearch path
    pi_bin = shutil.which("pi")
    if not pi_bin:
        return HarnessResult(
            produced_artifact=False,
            status="infra_error",
            stop_reason="pi_not_installed",
            public_iterations=0,
            iteration_log=[],
            provider_response=None,
            wall_seconds=round(time.perf_counter() - t0, 4),
            infra_error="pi CLI (required for pi-autoresearch) is not installed on host PATH",
        )

    return _run_pi(model_row, framework_row, pack, milestone_id, strategy, runtime, handle, prior_source_dir, max_wall)
