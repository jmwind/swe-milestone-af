"""Campaign coordinator: doctor, calibrate, plan, run, resume, fork, replay, and portable export."""
from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import sys
import tarfile
import tempfile
import uuid
from pathlib import Path
from typing import Any

from .db import Ledger, utc_now
from .harnesses import run_harness, verify_framework_conformance
from .hashing import canonical_json, sha256_json, short_id
from .packs import get_pack
from .registry import deterministic_trial_id, sync_builtins_to_ledger
from .runtime import BareMetalRuntime, GondolinRuntime, get_runtime, host_target_platform


def make_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


def run_doctor(ledger: Ledger) -> dict[str, Any]:
    """Check host prerequisites without requiring Docker or model credentials, and persist evidence."""
    bm = BareMetalRuntime().check()
    gond = GondolinRuntime().check()
    pi_path = shutil.which("pi")
    node_path = shutil.which("node")
    pw_path = shutil.which("playwright")
    git_path = shutil.which("git")
    providers = {
        "OPENAI_API_KEY": bool(os.environ.get("OPENAI_API_KEY")),
        "ANTHROPIC_API_KEY": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "GEMINI_API_KEY": bool(os.environ.get("GEMINI_API_KEY")),
    }
    report = {
        "checked_at": utc_now(),
        "host_os": platform.system(),
        "host_arch": platform.machine(),
        "target_platform": host_target_platform(),
        "python_version": sys.version.split()[0],
        "docker_required": False,
        "ledger_db": str(ledger.db_path),
        "artifacts_dir": str(ledger.artifacts_dir),
        "runtimes": {"bare-metal": bm, "gondolin": gond},
        "tools": {
            "git": bool(git_path),
            "node": bool(node_path),
            "playwright": bool(pw_path),
            "pi": bool(pi_path),
        },
        "provider_keys_present": providers,
    }
    check_id = short_id("chk", report, length=12)
    ledger.record_environment_check(
        check_id=check_id,
        host_os=report["host_os"],
        host_arch=report["host_arch"],
        py_ver=report["python_version"],
        results=report,
    )
    report["check_id"] = check_id
    return report


def plan_campaign(
    ledger: Ledger,
    name: str,
    pack_id: str,
    frameworks: list[str],
    models: list[str],
    harnesses: list[str],
    strategies: list[str] | None = None,
    seeds: list[int] | None = None,
    repeats: int = 1,
    runtime_name: str = "bare-metal",
    milestones: list[str] | None = None,
    is_calibration: bool = False,
    allow_new_revision: bool = False,
    parent_trial_id: str | None = None,
    parent_checkpoint_id: str | None = None,
) -> dict[str, Any]:
    """Freeze campaign inputs into an immutable plan and create deterministic trials."""
    sync_builtins_to_ledger(ledger)
    pack = get_pack(pack_id)
    rt = get_runtime(runtime_name)
    target = host_target_platform()
    strategies = strategies or ["evolve"]
    seeds = seeds or [1]
    milestones = milestones or list(pack.milestone_order)

    # Validate registry references exist
    fw_rows = {}
    for fid in frameworks:
        row = ledger.query_one("SELECT * FROM framework_releases WHERE release_id = ?", (fid,))
        if not row:
            raise ValueError(f"Unknown framework release: {fid}")
        fw_rows[fid] = row

    model_rows = {}
    for mid in models:
        row = ledger.query_one("SELECT * FROM model_configs WHERE model_config_id = ?", (mid,))
        if not row:
            raise ValueError(f"Unknown model config: {mid}")
        model_rows[mid] = row

    harness_rows = {}
    for hid in harnesses:
        row = ledger.query_one("SELECT * FROM harness_configs WHERE harness_config_id = ?", (hid,))
        if not row:
            raise ValueError(f"Unknown harness config: {hid}")
        harness_rows[hid] = row

    plan = {
        "pack_id": pack.pack_id,
        "pack_digest": pack.pack_digest(),
        "grader_digest": pack.grader_digest(),
        "target_platform": target,
        "runtime_backend": rt.name,
        "runtime_image_digest": rt.image_digest(),
        "frameworks": sorted(frameworks),
        "models": sorted(models),
        "harnesses": sorted(harnesses),
        "strategies": list(strategies),
        "seeds": list(seeds),
        "repeats": repeats,
        "milestones": milestones,
        "is_calibration": is_calibration,
        "parent_checkpoint_id": parent_checkpoint_id,
    }
    plan_digest = sha256_json(plan)
    campaign_id, revision, created = ledger.create_or_get_campaign(
        name=name,
        plan_digest=plan_digest,
        plan=plan,
        is_calibration=is_calibration,
        allow_new_revision=allow_new_revision,
    )

    # Check pack-level prerequisites (e.g., room-list-web needing Playwright)
    pack_ok, pack_skip_reason = True, None
    if hasattr(pack, "check_prerequisites"):
        pack_ok, pack_skip_reason = pack.check_prerequisites()

    trial_ids: list[str] = []
    skipped_count = 0
    for fid in frameworks:
        fw = fw_rows[fid]
        sup_packs = json.loads(fw["supported_packs_json"])
        sup_targets = json.loads(fw["supported_targets_json"])
        for mid in models:
            for hid in harnesses:
                for strat in strategies:
                    for seed in seeds:
                        for rep in range(1, repeats + 1):
                            tid = deterministic_trial_id(
                                campaign_id=campaign_id,
                                plan_digest=plan_digest,
                                pack_id=pack.pack_id,
                                framework_release_id=fid,
                                model_config_id=mid,
                                harness_config_id=hid,
                                strategy=strat,
                                seed=seed,
                                repeat_index=rep,
                                parent_checkpoint_id=parent_checkpoint_id,
                            )
                            status = "planned"
                            skip_reason = None
                            if pack.pack_id not in sup_packs:
                                status = "skipped"
                                skip_reason = f"Framework {fid} does not support pack {pack.pack_id}"
                            elif target not in sup_targets:
                                status = "skipped"
                                skip_reason = f"Framework {fid} does not support target {target}"
                            elif not pack_ok:
                                status = "skipped"
                                skip_reason = f"Pack prerequisite unavailable: {pack_skip_reason}"
                            if status == "skipped":
                                skipped_count += 1
                            ledger.insert_trial_if_missing(
                                {
                                    "trial_id": tid,
                                    "campaign_id": campaign_id,
                                    "pack_id": pack.pack_id,
                                    "pack_digest": pack.pack_digest(),
                                    "grader_digest": pack.grader_digest(),
                                    "target_platform": target,
                                    "runtime_backend": rt.name,
                                    "runtime_image_digest": rt.image_digest(),
                                    "framework_release_id": fid,
                                    "model_config_id": mid,
                                    "harness_config_id": hid,
                                    "strategy": strat,
                                    "seed": seed,
                                    "repeat_index": rep,
                                    "parent_trial_id": parent_trial_id,
                                    "parent_checkpoint_id": parent_checkpoint_id,
                                    "milestones": milestones,
                                    "status": status,
                                    "skip_reason": skip_reason,
                                }
                            )
                            trial_ids.append(tid)

    return {
        "campaign_id": campaign_id,
        "revision": revision,
        "created": created,
        "plan_digest": plan_digest,
        "trial_count": len(trial_ids),
        "skipped_count": skipped_count,
        "trial_ids": trial_ids,
    }


def _accepted_checkpoints_by_milestone(ledger: Ledger, trial_id: str) -> dict[str, dict[str, Any]]:
    """Return latest accepted checkpoint per milestone for a trial (supports clean resume)."""
    rows = ledger.query_all(
        """
        SELECT c.*, v.passed
        FROM checkpoints c
        JOIN verdicts v ON v.checkpoint_id = c.checkpoint_id
        WHERE c.trial_id = ? AND v.passed = 1
        ORDER BY c.created_at ASC
        """,
        (trial_id,),
    )
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out[r["milestone_id"]] = r
    return out


def execute_trial(
    ledger: Ledger,
    trial: dict[str, Any],
    worker_id: str,
    interrupt_after_milestone: str | None = None,
) -> dict[str, Any]:
    """Execute remaining milestones of one claimed trial, recording attempts, checkpoints, and hidden verdicts."""
    pack = get_pack(trial["pack_id"])
    rt = get_runtime(trial["runtime_backend"])
    fw_row = ledger.query_one("SELECT * FROM framework_releases WHERE release_id = ?", (trial["framework_release_id"],))
    model_row = ledger.query_one("SELECT * FROM model_configs WHERE model_config_id = ?", (trial["model_config_id"],))
    harness_row = ledger.query_one("SELECT * FROM harness_configs WHERE harness_config_id = ?", (trial["harness_config_id"],))
    assert fw_row and model_row and harness_row

    milestones: list[str] = json.loads(trial["milestones_json"])
    accepted = _accepted_checkpoints_by_milestone(ledger, trial["trial_id"])

    # If forked from a parent checkpoint (e.g. M2), seed prior_cp from it
    prior_cp: dict[str, Any] | None = None
    m2_cp: dict[str, Any] | None = accepted.get("M2")
    if trial.get("parent_checkpoint_id"):
        parent_cp = ledger.query_one("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (trial["parent_checkpoint_id"],))
        if parent_cp:
            prior_cp = parent_cp
            if parent_cp["milestone_id"] == "M2":
                m2_cp = parent_cp

    all_passed = True
    last_status = "completed"
    for ms in milestones:
        if ms in accepted:
            prior_cp = accepted[ms]
            if ms == "M2":
                m2_cp = accepted[ms]
            continue

        attempt_idx = ledger.next_attempt_index(trial["trial_id"], ms)
        attempt_id = short_id("att", {"trial": trial["trial_id"], "ms": ms, "idx": attempt_idx, "ts": utc_now()}, 14)
        ledger.start_attempt(attempt_id, trial["trial_id"], ms, attempt_idx, worker_id)

        handle = rt.start_worker(label=f"{ms}-{attempt_idx}")
        prior_dir: Path | None = None
        try:
            # Determine what source enters the builder workspace based on strategy
            strategy = trial["strategy"]
            if prior_cp is not None and strategy in ("evolve", "patch-fork"):
                art = ledger.get_artifact(prior_cp["source_artifact_digest"])
                if art:
                    prior_dir = handle.scratch_dir / "prior_source"
                    ledger.artifacts.extract_directory(art["storage_relpath"], prior_dir)
                    # Copy prior source into editable workspace for patch/evolve
                    shutil.copytree(prior_dir, handle.workspace_dir, dirs_exist_ok=True)

            hres = run_harness(
                harness_row=harness_row,
                model_row=model_row,
                framework_row=fw_row,
                pack=pack,
                milestone_id=ms,
                strategy=strategy,
                runtime=rt,
                handle=handle,
                prior_source_dir=prior_dir,
            )

            conformance = (
                verify_framework_conformance(handle.workspace_dir, fw_row)
                if hres.produced_artifact
                else {"passed": False, "issues": ["No artifact produced"]}
            )
            ev_digest = ledger.store_json_artifact(
                {"harness_evidence": hres.evidence, "conformance": conformance},
                kind="evidence_log",
                metadata={"trial_id": trial["trial_id"], "milestone_id": ms, "attempt_id": attempt_id},
            )
            pr = hres.provider_response
            ledger.finish_attempt(
                attempt_id,
                {
                    "status": hres.status,
                    "stop_reason": hres.stop_reason,
                    "public_iterations": hres.public_iterations,
                    "iteration_log_json": canonical_json(hres.iteration_log),
                    "actual_provider": pr.actual_provider if pr else model_row["provider"],
                    "returned_model_id": pr.returned_model_id if pr else None,
                    "request_id": pr.request_id if pr else None,
                    "input_tokens": pr.input_tokens if pr else None,
                    "output_tokens": pr.output_tokens if pr else None,
                    "cache_read_tokens": pr.cache_read_tokens if pr else None,
                    "cache_write_tokens": pr.cache_write_tokens if pr else None,
                    "metering_source": pr.metering_source if pr else "unknown",
                    "price_basis_json": model_row["settings_json"],
                    "derived_usd": pr.derived_usd if pr else None,
                    "unknown_cost": 1 if (pr is None or pr.unknown_cost) else 0,
                    "wall_seconds": hres.wall_seconds,
                    "cold_setup_seconds": handle.cold_setup_seconds,
                    "warm_startup_seconds": handle.warm_startup_seconds,
                    "peak_memory_mb": hres.peak_memory_mb,
                    "disk_footprint_mb": hres.disk_footprint_mb,
                    "infra_error": hres.infra_error,
                    "conformance_json": canonical_json(conformance),
                    "evidence_artifact_digest": ev_digest,
                },
            )

            if not hres.produced_artifact:
                all_passed = False
                last_status = "failed"
                break

            # Freeze selected artifact BEFORE independent hidden grading
            src_digest = ledger.store_directory_artifact(
                handle.workspace_dir,
                kind="source_bundle",
                metadata={"trial_id": trial["trial_id"], "milestone_id": ms, "framework": fw_row["release_id"]},
            )
            cp_id = short_id("cp", {"attempt": attempt_id, "src": src_digest}, 14)
            prior_m2_digest = m2_cp["source_artifact_digest"] if (ms == "M3" and m2_cp) else (
                prior_cp["source_artifact_digest"] if prior_cp else None
            )
            ledger.record_checkpoint(
                checkpoint_id=cp_id,
                trial_id=trial["trial_id"],
                attempt_id=attempt_id,
                milestone_id=ms,
                source_artifact_digest=src_digest,
                prior_checkpoint_id=m2_cp["checkpoint_id"] if (ms == "M3" and m2_cp) else (
                    prior_cp["checkpoint_id"] if prior_cp else None
                ),
                prior_artifact_digest=prior_m2_digest,
            )

            # Independent evaluator workspace (zero model credentials)
            verdict = _grade_frozen_checkpoint(ledger, pack, cp_id, ms, src_digest, prior_m2_digest, conformance)
            if not verdict["passed"]:
                all_passed = False
                last_status = "failed"
                break

            prior_cp = ledger.query_one("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (cp_id,))
            if ms == "M2":
                m2_cp = prior_cp

            if interrupt_after_milestone and ms == interrupt_after_milestone:
                all_passed = False
                last_status = "interrupted"
                break
        finally:
            rt.destroy(handle)

    ledger.update_trial_status(trial["trial_id"], last_status, clear_claim=True)
    return {"trial_id": trial["trial_id"], "status": last_status, "passed": all_passed}


def _grade_frozen_checkpoint(
    ledger: Ledger,
    pack: Any,
    checkpoint_id: str,
    milestone_id: str,
    source_digest: str,
    prior_m2_digest: str | None,
    conformance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract frozen artifact(s) into a clean evaluator dir and append an immutable verdict."""
    with tempfile.TemporaryDirectory(prefix="swe-af-eval-") as tmp:
        tmp_dir = Path(tmp)
        cand_dir = tmp_dir / "candidate"
        art = ledger.get_artifact(source_digest)
        if not art:
            raise ValueError(f"Missing artifact {source_digest}")
        ledger.artifacts.extract_directory(art["storage_relpath"], cand_dir)

        prior_dir: Path | None = None
        mig_milestones = getattr(pack, "migration_milestones", ("M3",))
        if milestone_id in mig_milestones and prior_m2_digest:
            p_art = ledger.get_artifact(prior_m2_digest)
            if p_art:
                prior_dir = tmp_dir / "prior_release"
                ledger.artifacts.extract_directory(p_art["storage_relpath"], prior_dir)

        gres = pack.grade(cand_dir, milestone_id, prior_m2_dir=prior_dir)
        reqs = list(gres.requirements)
        m_passed = gres.mandatory_passed
        m_total = gres.mandatory_total
        if conformance is not None:
            m_total += 1
            if conformance.get("passed"):
                m_passed += 1
            reqs.append(
                {
                    "id": "AF.framework_conformance",
                    "mandatory": True,
                    "passed": bool(conformance.get("passed")),
                    "detail": "ok" if conformance.get("passed") else "; ".join(conformance.get("issues", [])),
                    "elapsed_ms": 0.0,
                }
            )
        final_pass = bool(gres.passed and (conformance is None or conformance.get("passed")))
        ev_digest = ledger.store_json_artifact(
            {"requirements": reqs, "performance": gres.performance, "migration_passed": gres.migration_passed},
            kind="evidence_log",
            metadata={"checkpoint_id": checkpoint_id, "milestone_id": milestone_id, "grader": pack.grader_version},
        )
        verdict_id = short_id("vrd", {"cp": checkpoint_id, "grader": pack.grader_digest(), "ts": utc_now()}, 14)
        ledger.record_verdict(
            verdict_id=verdict_id,
            checkpoint_id=checkpoint_id,
            milestone_id=milestone_id,
            evaluator_revision=pack.grader_version,
            grader_digest=pack.grader_digest(),
            passed=final_pass,
            mandatory_passed=m_passed,
            mandatory_total=m_total,
            migration_passed=gres.migration_passed,
            requirements=reqs,
            performance=gres.performance,
            evidence_artifact_digest=ev_digest,
        )
        return {
            "verdict_id": verdict_id,
            "checkpoint_id": checkpoint_id,
            "milestone_id": milestone_id,
            "passed": final_pass,
            "mandatory_passed": m_passed,
            "mandatory_total": m_total,
            "migration_passed": gres.migration_passed,
            "requirements": reqs,
            "performance": gres.performance,
        }


def run_campaign(
    ledger: Ledger,
    campaign_id: str | None = None,
    trial_id: str | None = None,
    max_trials: int | None = None,
    interrupt_after_milestone: str | None = None,
) -> list[dict[str, Any]]:
    """Claim and run planned/interrupted trials sequentially until none remain (or max_trials hit)."""
    worker_id = make_worker_id()
    results: list[dict[str, Any]] = []
    while True:
        if max_trials is not None and len(results) >= max_trials:
            break
        trial = ledger.claim_next_trial(worker_id=worker_id, campaign_id=campaign_id, trial_id=trial_id)
        if not trial:
            break
        res = execute_trial(ledger, trial, worker_id=worker_id, interrupt_after_milestone=interrupt_after_milestone)
        results.append(res)
    return results


def run_calibrate(ledger: Ledger, name: str = "calibration") -> dict[str, Any]:
    """Credential-free, Docker-free calibration proving both passing lineage and M3 migration failure detection."""
    sync_builtins_to_ledger(ledger)
    # 1. Passing calibration across raw, pi, pi-autoresearch on room-list-micro
    plan_ok = plan_campaign(
        ledger=ledger,
        name=name,
        pack_id="room-list-micro",
        frameworks=["none@platform-py3"],
        models=["fixture-oracle", "fixture-m3-migration-bug"],
        harnesses=["fixture-raw@v1", "fixture-pi@v1", "fixture-autoresearch@v2"],
        strategies=["evolve"],
        seeds=[1],
        repeats=1,
        is_calibration=True,
    )
    results = run_campaign(ledger, campaign_id=plan_ok["campaign_id"])
    return {
        "campaign_id": plan_ok["campaign_id"],
        "plan_digest": plan_ok["plan_digest"],
        "trials_run": len(results),
        "results": results,
    }


def fork_from_checkpoint(
    ledger: Ledger,
    parent_checkpoint_id: str,
    campaign_name: str,
    models: list[str] | None = None,
    harnesses: list[str] | None = None,
    frameworks: list[str] | None = None,
    strategies: list[str] | None = None,
    seeds: list[int] | None = None,
) -> dict[str, Any]:
    """Fork one accepted M2 checkpoint into controlled patch-fork vs rewrite-fork M3 trials."""
    cp = ledger.query_one("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (parent_checkpoint_id,))
    if not cp:
        raise ValueError(f"Checkpoint not found: {parent_checkpoint_id}")
    parent_trial = ledger.query_one("SELECT * FROM trials WHERE trial_id = ?", (cp["trial_id"],))
    assert parent_trial

    pack = get_pack(parent_trial["pack_id"])
    idx = pack.milestone_order.index(cp["milestone_id"])
    remaining = pack.milestone_order[idx + 1 :]
    if not remaining:
        raise ValueError(f"Checkpoint {parent_checkpoint_id} is already at final milestone {cp['milestone_id']}")

    return plan_campaign(
        ledger=ledger,
        name=campaign_name,
        pack_id=parent_trial["pack_id"],
        frameworks=frameworks or [parent_trial["framework_release_id"]],
        models=models or [parent_trial["model_config_id"]],
        harnesses=harnesses or [parent_trial["harness_config_id"]],
        strategies=strategies or ["patch-fork", "rewrite-fork"],
        seeds=seeds or [int(parent_trial["seed"])],
        repeats=1,
        runtime_name=parent_trial["runtime_backend"],
        milestones=remaining,
        parent_trial_id=parent_trial["trial_id"],
        parent_checkpoint_id=parent_checkpoint_id,
    )


def replay_checkpoint(ledger: Ledger, checkpoint_id: str) -> dict[str, Any]:
    """Regrade a frozen checkpoint without any model call and append a new verdict."""
    cp = ledger.query_one("SELECT * FROM checkpoints WHERE checkpoint_id = ?", (checkpoint_id,))
    if not cp:
        raise ValueError(f"Checkpoint not found: {checkpoint_id}")
    trial = ledger.query_one("SELECT * FROM trials WHERE trial_id = ?", (cp["trial_id"],))
    assert trial
    fw_row = ledger.query_one("SELECT * FROM framework_releases WHERE release_id = ?", (trial["framework_release_id"],))
    assert fw_row
    pack = get_pack(trial["pack_id"])

    # Verify conformance against frozen source artifact
    with tempfile.TemporaryDirectory(prefix="swe-af-reconf-") as tmp:
        cand_dir = Path(tmp) / "cand"
        art = ledger.get_artifact(cp["source_artifact_digest"])
        assert art
        ledger.artifacts.extract_directory(art["storage_relpath"], cand_dir)
        conformance = verify_framework_conformance(cand_dir, fw_row)

    return _grade_frozen_checkpoint(
        ledger=ledger,
        pack=pack,
        checkpoint_id=checkpoint_id,
        milestone_id=cp["milestone_id"],
        source_digest=cp["source_artifact_digest"],
        prior_m2_digest=cp.get("prior_artifact_digest"),
        conformance=conformance,
    )


def export_trial_bundle(ledger: Ledger, trial_id: str, out_path: Path) -> dict[str, Any]:
    """Export one complete trial + its parent/artifacts so another developer can regrade offline."""
    trial = ledger.query_one("SELECT * FROM trials WHERE trial_id = ?", (trial_id,))
    if not trial:
        raise ValueError(f"Trial not found: {trial_id}")
    fw = ledger.query_one("SELECT * FROM framework_releases WHERE release_id = ?", (trial["framework_release_id"],))
    model = ledger.query_one("SELECT * FROM model_configs WHERE model_config_id = ?", (trial["model_config_id"],))
    harness = ledger.query_one("SELECT * FROM harness_configs WHERE harness_config_id = ?", (trial["harness_config_id"],))
    campaign = ledger.query_one("SELECT * FROM campaigns WHERE campaign_id = ?", (trial["campaign_id"],))
    attempts = ledger.query_all("SELECT * FROM attempts WHERE trial_id = ? ORDER BY milestone_id, attempt_index", (trial_id,))
    checkpoints = ledger.query_all("SELECT * FROM checkpoints WHERE trial_id = ? ORDER BY created_at", (trial_id,))
    cp_ids = [c["checkpoint_id"] for c in checkpoints]
    verdicts = (
        ledger.query_all(
            f"SELECT * FROM verdicts WHERE checkpoint_id IN ({','.join('?' for _ in cp_ids)}) ORDER BY graded_at",
            tuple(cp_ids),
        )
        if cp_ids
        else []
    )

    digests: set[str] = set()
    for c in checkpoints:
        digests.add(c["source_artifact_digest"])
        if c.get("prior_artifact_digest"):
            digests.add(c["prior_artifact_digest"])
    for a in attempts:
        if a.get("evidence_artifact_digest"):
            digests.add(a["evidence_artifact_digest"])
    for v in verdicts:
        if v.get("evidence_artifact_digest"):
            digests.add(v["evidence_artifact_digest"])

    art_rows = [ledger.get_artifact(d) for d in sorted(digests)]
    art_rows = [a for a in art_rows if a is not None]

    bundle = {
        "format": "swe-milestone-af-run-bundle-v1",
        "exported_at": utc_now(),
        "campaign": campaign,
        "framework_release": fw,
        "model_config": model,
        "harness_config": harness,
        "trial": trial,
        "attempts": attempts,
        "checkpoints": checkpoints,
        "verdicts": verdicts,
        "artifacts": art_rows,
    }
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="swe-af-exp-") as tmp:
        mf = Path(tmp) / "run_bundle.json"
        mf.write_text(json.dumps(bundle, indent=2, sort_keys=True), encoding="utf-8")
        with tarfile.open(out_path, "w:gz") as tf:
            tf.add(mf, arcname="run_bundle.json")
            for a in art_rows:
                fpath = ledger.artifacts.path_for(a["storage_relpath"])
                if fpath.exists():
                    tf.add(fpath, arcname=f"artifacts/{a['storage_relpath']}")
    return {"bundle_path": str(out_path), "trial_id": trial_id, "checkpoints": len(checkpoints), "artifacts": len(art_rows)}


def regrade_exported_bundle(bundle_path: Path) -> dict[str, Any]:
    """Independently regrade a portable run bundle in a throwaway temp ledger without any model call."""
    with tempfile.TemporaryDirectory(prefix="swe-af-regrade-") as tmp:
        root = Path(tmp)
        with tarfile.open(bundle_path, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                dest = (root / member.name).resolve()
                if not str(dest).startswith(str(root.resolve()) + os.sep):
                    raise ValueError(f"Unsafe path: {member.name}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    dest.write_bytes(src.read())

        data = json.loads((root / "run_bundle.json").read_text(encoding="utf-8"))
        ledger = Ledger(root / "temp.sqlite3", root / "artifacts")
        for a in data["artifacts"]:
            ledger.record_artifact(
                a["digest"], a["size_bytes"], a["format"], a["kind"], a["storage_relpath"], json.loads(a["metadata_json"])
            )
        fw = data["framework_release"]
        pack = get_pack(data["trial"]["pack_id"])

        regraded: list[dict[str, Any]] = []
        for cp in data["checkpoints"]:
            with tempfile.TemporaryDirectory(prefix="swe-af-rg-cp-") as cp_tmp:
                cand_dir = Path(cp_tmp) / "cand"
                art = ledger.get_artifact(cp["source_artifact_digest"])
                assert art
                ledger.artifacts.extract_directory(art["storage_relpath"], cand_dir)
                conformance = verify_framework_conformance(cand_dir, fw)
                prior_dir = None
                mig_milestones = getattr(pack, "migration_milestones", ("M3",))
                if cp["milestone_id"] in mig_milestones and cp.get("prior_artifact_digest"):
                    p_art = ledger.get_artifact(cp["prior_artifact_digest"])
                    if p_art:
                        prior_dir = Path(cp_tmp) / "prior_release"
                        ledger.artifacts.extract_directory(p_art["storage_relpath"], prior_dir)
                gres = pack.grade(cand_dir, cp["milestone_id"], prior_m2_dir=prior_dir)
                regraded.append(
                    {
                        "checkpoint_id": cp["checkpoint_id"],
                        "milestone_id": cp["milestone_id"],
                        "source_artifact_digest": cp["source_artifact_digest"],
                        "passed": bool(gres.passed and conformance["passed"]),
                        "migration_passed": gres.migration_passed,
                        "conformance_passed": conformance["passed"],
                        "requirements": gres.requirements,
                    }
                )
        return {
            "trial_id": data["trial"]["trial_id"],
            "pack_id": data["trial"]["pack_id"],
            "framework_release_id": fw["release_id"],
            "framework_resolved_digest": fw["resolved_digest"],
            "model_config_id": data["model_config"]["model_config_id"],
            "harness_config_id": data["harness_config"]["harness_config_id"],
            "regraded_checkpoints": regraded,
        }
