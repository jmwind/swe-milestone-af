"""Offline SQLite reporting, cross-campaign comparison, fork portfolio accounting, and JSONL/CSV export."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from .db import Ledger


def build_report_data(
    ledger: Ledger,
    campaign_id: str | None = None,
    include_fixtures: bool = True,
    include_calibration: bool = True,
) -> dict[str, Any]:
    """Assemble the complete offline analytics payload for CLI, JSON/CSV export, and the interactive Results Viewer."""
    campaigns = ledger.query_all("SELECT * FROM campaigns ORDER BY created_at DESC")
    frameworks = {r["release_id"]: r for r in ledger.query_all("SELECT * FROM framework_releases")}
    models = {r["model_config_id"]: r for r in ledger.query_all("SELECT * FROM model_configs")}
    harnesses = {r["harness_config_id"]: r for r in ledger.query_all("SELECT * FROM harness_configs")}
    env_checks = ledger.query_all("SELECT * FROM environment_checks ORDER BY checked_at DESC LIMIT 5")

    clauses: list[str] = []
    params: list[Any] = []
    if campaign_id:
        clauses.append("t.campaign_id = ?")
        params.append(campaign_id)
    if not include_calibration:
        clauses.append("c.is_calibration = 0")
    if not include_fixtures:
        clauses.append("m.is_fixture = 0")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    trials = ledger.query_all(
        f"""
        SELECT t.*, c.name AS campaign_name, c.revision AS campaign_revision, c.is_calibration,
               f.framework_key, f.version_label AS framework_version, f.resolved_digest AS framework_digest,
               m.provider, m.requested_model_id, m.supplied_revision, m.is_alias, m.is_fixture,
               h.harness_kind, h.harness_version, h.extension_version, h.tool_access
        FROM trials t
        JOIN campaigns c ON c.campaign_id = t.campaign_id
        JOIN framework_releases f ON f.release_id = t.framework_release_id
        JOIN model_configs m ON m.model_config_id = t.model_config_id
        JOIN harness_configs h ON h.harness_config_id = t.harness_config_id
        {where_sql}
        ORDER BY t.created_at DESC
        """,
        tuple(params),
    )

    attempts_all = ledger.query_all("SELECT * FROM attempts ORDER BY started_at ASC")
    checkpoints_all = ledger.query_all("SELECT * FROM checkpoints ORDER BY created_at ASC")
    verdicts_all = ledger.query_all("SELECT * FROM verdicts ORDER BY graded_at ASC")

    attempts_by_trial: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for a in attempts_all:
        attempts_by_trial[a["trial_id"]].append(a)

    cps_by_trial: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cp_by_id: dict[str, dict[str, Any]] = {}
    for cp in checkpoints_all:
        cps_by_trial[cp["trial_id"]].append(cp)
        cp_by_id[cp["checkpoint_id"]] = cp

    verdicts_by_cp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for v in verdicts_all:
        verdicts_by_cp[v["checkpoint_id"]].append(v)

    enriched_trials: list[dict[str, Any]] = []
    # Group cells by (pack_id, grader_digest, target_platform, framework_release_id, model_config_id, harness_config_id, strategy)
    cell_groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)

    for t in trials:
        tid = t["trial_id"]
        t_attempts = attempts_by_trial.get(tid, [])
        t_cps = cps_by_trial.get(tid, [])
        milestones = json.loads(t["milestones_json"])

        total_usd = 0.0
        unknown_cost_attempts = 0
        total_wall = 0.0
        total_human_min = 0.0
        returned_models: set[str] = set()
        stage_outcomes: dict[str, dict[str, Any]] = {}

        for ms in milestones:
            ms_atts = [a for a in t_attempts if a["milestone_id"] == ms]
            ms_cps = [c for c in t_cps if c["milestone_id"] == ms]
            latest_v = None
            if ms_cps:
                vs = verdicts_by_cp.get(ms_cps[-1]["checkpoint_id"], [])
                if vs:
                    latest_v = vs[-1]
            ms_usd = sum(float(a["derived_usd"]) for a in ms_atts if a["derived_usd"] is not None)
            ms_wall = sum(float(a["wall_seconds"]) for a in ms_atts if a["wall_seconds"] is not None)
            ms_status = "not_started"
            if t["status"] == "skipped":
                ms_status = "skipped"
            elif latest_v is not None:
                ms_status = "accepted" if latest_v["passed"] else "failed"
            elif ms_atts:
                last_a = ms_atts[-1]
                if last_a["status"] == "running":
                    ms_status = "running"
                elif last_a["status"] == "interrupted":
                    ms_status = "interrupted"
                else:
                    ms_status = "failed"
            stage_outcomes[ms] = {
                "status": ms_status,
                "attempts": len(ms_atts),
                "usd": round(ms_usd, 6),
                "wall_seconds": round(ms_wall, 4),
                "checkpoint_id": ms_cps[-1]["checkpoint_id"] if ms_cps else None,
                "source_digest": ms_cps[-1]["source_artifact_digest"] if ms_cps else None,
                "migration_passed": latest_v["migration_passed"] if latest_v else None,
                "mandatory_passed": latest_v["mandatory_passed"] if latest_v else 0,
                "mandatory_total": latest_v["mandatory_total"] if latest_v else 0,
            }

        for a in t_attempts:
            if a["derived_usd"] is not None:
                total_usd += float(a["derived_usd"])
            if a["unknown_cost"]:
                unknown_cost_attempts += 1
            if a["wall_seconds"] is not None:
                total_wall += float(a["wall_seconds"])
            total_human_min += float(a["human_minutes"] or 0.0)
            if a["returned_model_id"]:
                returned_models.add(a["returned_model_id"])

        accepted_milestones = sum(1 for s in stage_outcomes.values() if s["status"] == "accepted")
        final_ms = milestones[-1] if milestones else None
        shipped_final = bool(final_ms and stage_outcomes.get(final_ms, {}).get("status") == "accepted")

        parent_digest = None
        if t.get("parent_checkpoint_id") and t["parent_checkpoint_id"] in cp_by_id:
            parent_digest = cp_by_id[t["parent_checkpoint_id"]]["source_artifact_digest"]

        # Attach full drill-down details for viewer
        detailed_cps = []
        for c in t_cps:
            vs = []
            for v in verdicts_by_cp.get(c["checkpoint_id"], []):
                vs.append(
                    {
                        "verdict_id": v["verdict_id"],
                        "evaluator_revision": v["evaluator_revision"],
                        "grader_digest": v["grader_digest"],
                        "passed": bool(v["passed"]),
                        "mandatory_passed": v["mandatory_passed"],
                        "mandatory_total": v["mandatory_total"],
                        "migration_passed": None if v["migration_passed"] is None else bool(v["migration_passed"]),
                        "requirements": json.loads(v["requirements_json"]),
                        "performance": json.loads(v["performance_json"]),
                        "graded_at": v["graded_at"],
                    }
                )
            detailed_cps.append(
                {
                    "checkpoint_id": c["checkpoint_id"],
                    "attempt_id": c["attempt_id"],
                    "milestone_id": c["milestone_id"],
                    "source_artifact_digest": c["source_artifact_digest"],
                    "prior_checkpoint_id": c["prior_checkpoint_id"],
                    "prior_artifact_digest": c["prior_artifact_digest"],
                    "created_at": c["created_at"],
                    "verdicts": vs,
                }
            )

        detailed_attempts = []
        for a in t_attempts:
            detailed_attempts.append(
                {
                    "attempt_id": a["attempt_id"],
                    "milestone_id": a["milestone_id"],
                    "attempt_index": a["attempt_index"],
                    "status": a["status"],
                    "stop_reason": a["stop_reason"],
                    "public_iterations": a["public_iterations"],
                    "iteration_log": json.loads(a["iteration_log_json"]) if a["iteration_log_json"] else [],
                    "actual_provider": a["actual_provider"],
                    "returned_model_id": a["returned_model_id"],
                    "request_id": a["request_id"],
                    "input_tokens": a["input_tokens"],
                    "output_tokens": a["output_tokens"],
                    "metering_source": a["metering_source"],
                    "derived_usd": a["derived_usd"],
                    "unknown_cost": bool(a["unknown_cost"]),
                    "wall_seconds": a["wall_seconds"],
                    "cold_setup_seconds": a["cold_setup_seconds"],
                    "warm_startup_seconds": a["warm_startup_seconds"],
                    "peak_memory_mb": a["peak_memory_mb"],
                    "disk_footprint_mb": a["disk_footprint_mb"],
                    "infra_error": a["infra_error"],
                    "conformance": json.loads(a["conformance_json"]) if a["conformance_json"] else None,
                    "started_at": a["started_at"],
                    "finished_at": a["finished_at"],
                }
            )

        enriched = {
            "trial_id": tid,
            "campaign_id": t["campaign_id"],
            "campaign_name": t["campaign_name"],
            "is_calibration": bool(t["is_calibration"]),
            "is_fixture": bool(t["is_fixture"]),
            "pack_id": t["pack_id"],
            "pack_digest": t["pack_digest"],
            "grader_digest": t["grader_digest"],
            "target_platform": t["target_platform"],
            "runtime_backend": t["runtime_backend"],
            "framework_release_id": t["framework_release_id"],
            "framework_key": t["framework_key"],
            "framework_version": t["framework_version"],
            "framework_digest": t["framework_digest"],
            "model_config_id": t["model_config_id"],
            "provider": t["provider"],
            "requested_model_id": t["requested_model_id"],
            "returned_models": sorted(returned_models),
            "harness_config_id": t["harness_config_id"],
            "harness_kind": t["harness_kind"],
            "extension_version": t["extension_version"],
            "strategy": t["strategy"],
            "seed": t["seed"],
            "repeat_index": t["repeat_index"],
            "parent_trial_id": t["parent_trial_id"],
            "parent_checkpoint_id": t["parent_checkpoint_id"],
            "parent_artifact_digest": parent_digest,
            "milestones": milestones,
            "status": t["status"],
            "skip_reason": t["skip_reason"],
            "shipped_final": shipped_final,
            "accepted_milestones": accepted_milestones,
            "total_usd": round(total_usd, 6),
            "unknown_cost_attempts": unknown_cost_attempts,
            "total_wall_seconds": round(total_wall, 4),
            "total_human_minutes": round(total_human_min, 2),
            "stage_outcomes": stage_outcomes,
            "attempts": detailed_attempts,
            "checkpoints": detailed_cps,
            "created_at": t["created_at"],
        }
        enriched_trials.append(enriched)
        cell_key = (
            t["pack_id"],
            t["grader_digest"][:12],
            t["target_platform"],
            t["framework_release_id"],
            t["model_config_id"],
            t["harness_config_id"],
            t["strategy"],
        )
        cell_groups[cell_key].append(enriched)

    # Aggregate comparison matrix rows
    comparison_rows: list[dict[str, Any]] = []
    for key, grp in sorted(cell_groups.items()):
        pack_id, grader_short, platform_str, fw_id, model_id, harness_id, strat = key
        non_skipped = [x for x in grp if x["status"] != "skipped"]
        skipped = [x for x in grp if x["status"] == "skipped"]
        accepted_final = sum(1 for x in non_skipped if x["shipped_final"])
        denom = len(non_skipped)
        # Cumulative spend includes ALL attempts (failed included) in numerator!
        cum_usd = sum(x["total_usd"] for x in non_skipped)
        unknown_costs = sum(x["unknown_cost_attempts"] for x in non_skipped)
        cum_wall = sum(x["total_wall_seconds"] for x in non_skipped)
        cum_human = sum(x["total_human_minutes"] for x in non_skipped)
        spend_per_accepted: float | str = round(cum_usd / accepted_final, 6) if accepted_final > 0 else "unreached"

        # Per-stage funnel (dynamically supports M0..M8+ across packs)
        ms_seen: list[str] = []
        for x in non_skipped:
            for m in x["milestones"]:
                if m not in ms_seen:
                    ms_seen.append(m)
        if not ms_seen:
            ms_seen = ["M0", "M1", "M2", "M3"]
        ms_seen.sort(key=lambda m: (int(m[1:]) if m.startswith("M") and m[1:].isdigit() else 999, m))
        stage_funnel: dict[str, dict[str, int]] = {}
        for ms in ms_seen:
            started = sum(1 for x in non_skipped if ms in x["stage_outcomes"] and x["stage_outcomes"][ms]["status"] != "not_started")
            acc = sum(1 for x in non_skipped if x["stage_outcomes"].get(ms, {}).get("status") == "accepted")
            fail = sum(1 for x in non_skipped if x["stage_outcomes"].get(ms, {}).get("status") in ("failed", "interrupted"))
            stage_funnel[ms] = {"started": started, "accepted": acc, "failed": fail}

        comparison_rows.append(
            {
                "pack_id": pack_id,
                "grader_short": grader_short,
                "target_platform": platform_str,
                "framework_release_id": fw_id,
                "framework_key": grp[0]["framework_key"],
                "framework_version": grp[0]["framework_version"],
                "model_config_id": model_id,
                "provider": grp[0]["provider"],
                "harness_config_id": harness_id,
                "harness_kind": grp[0]["harness_kind"],
                "strategy": strat,
                "is_fixture": grp[0]["is_fixture"],
                "is_calibration": all(x["is_calibration"] for x in grp),
                "denominator": denom,
                "skipped": len(skipped),
                "accepted_final": accepted_final,
                "pass_rate": round(accepted_final / denom, 4) if denom > 0 else None,
                "cumulative_usd": round(cum_usd, 6),
                "spend_per_accepted_usd": spend_per_accepted,
                "unknown_cost_attempts": unknown_costs,
                "total_wall_seconds": round(cum_wall, 4),
                "total_human_minutes": round(cum_human, 2),
                "stage_funnel": stage_funnel,
            }
        )

    # Fork comparisons grouped by common parent_checkpoint_id (shared prefix counted ONCE!)
    forks_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for t in enriched_trials:
        if t["parent_checkpoint_id"]:
            forks_by_parent[t["parent_checkpoint_id"]].append(t)

    fork_comparisons: list[dict[str, Any]] = []
    for pcp_id, branches in forks_by_parent.items():
        pcp = cp_by_id.get(pcp_id)
        prefix_usd = 0.0
        if pcp:
            # Shared prefix cost counted ONCE from parent trial up through parent milestone
            p_atts = attempts_by_trial.get(pcp["trial_id"], [])
            prefix_usd = sum(float(a["derived_usd"]) for a in p_atts if a["derived_usd"] is not None)
        branch_usd = sum(b["total_usd"] for b in branches)
        fork_comparisons.append(
            {
                "parent_checkpoint_id": pcp_id,
                "parent_milestone": pcp["milestone_id"] if pcp else "M2",
                "parent_artifact_digest": pcp["source_artifact_digest"] if pcp else None,
                "shared_prefix_usd": round(prefix_usd, 6),
                "combined_portfolio_usd": round(prefix_usd + branch_usd, 6),
                "branches": [
                    {
                        "trial_id": b["trial_id"],
                        "strategy": b["strategy"],
                        "model_config_id": b["model_config_id"],
                        "framework_release_id": b["framework_release_id"],
                        "harness_config_id": b["harness_config_id"],
                        "shipped_final": b["shipped_final"],
                        "branch_usd": b["total_usd"],
                        "wall_seconds": b["total_wall_seconds"],
                        "m3_migration_passed": b["stage_outcomes"].get("M3", {}).get("migration_passed"),
                    }
                    for b in branches
                ],
            }
        )

    return {
        "generated_at": ledger.query_one("SELECT datetime('now') AS t")["t"] + "Z",
        "campaigns": campaigns,
        "framework_count": len(frameworks),
        "model_count": len(models),
        "harness_count": len(harnesses),
        "environment_checks": env_checks,
        "comparison": comparison_rows,
        "forks": fork_comparisons,
        "trials": enriched_trials,
    }


def export_jsonl(report: dict[str, Any], out_path: Path) -> int:
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        for t in report["trials"]:
            f.write(json.dumps(t, sort_keys=True) + "\n")
    return len(report["trials"])


def export_csv(report: dict[str, Any], out_path: Path) -> int:
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "pack_id",
        "target_platform",
        "framework_release_id",
        "model_config_id",
        "harness_config_id",
        "strategy",
        "is_fixture",
        "is_calibration",
        "denominator",
        "skipped",
        "accepted_final",
        "pass_rate",
        "cumulative_usd",
        "spend_per_accepted_usd",
        "unknown_cost_attempts",
        "total_wall_seconds",
    ]
    with out_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in report["comparison"]:
            w.writerow({k: row.get(k) for k in fields})
    return len(report["comparison"])


def format_text_report(report: dict[str, Any]) -> str:
    lines = ["=== SWE-Milestone-AF Comparison Report ==="]
    rows = report["comparison"]
    if not rows:
        lines.append("No trials match the current filters.")
        return "\n".join(lines)

    hdr = f"{'Framework':20} {'Model':24} {'Harness':22} {'Strategy':12} {'Pass':7} {'$/Acc':10} {'Wall(s)':8} {'Stage Funnel'}"
    lines.append(hdr)
    lines.append("-" * len(hdr))
    for r in rows:
        pass_str = f"{r['accepted_final']}/{r['denominator']}" if r["denominator"] else f"skip({r['skipped']})"
        spa = f"${r['spend_per_accepted_usd']:.4f}" if isinstance(r["spend_per_accepted_usd"], (int, float)) else str(r["spend_per_accepted_usd"])
        funnel = " ".join(
            f"{ms}:{r['stage_funnel'][ms]['accepted']}/{r['stage_funnel'][ms]['started']}"
            for ms in r["stage_funnel"]
        )
        tag = " [FIXTURE]" if r["is_fixture"] else ""
        lines.append(
            f"{r['framework_release_id'][:20]:20} {r['model_config_id'][:24]:24} {r['harness_config_id'][:22]:22} "
            f"{r['strategy'][:12]:12} {pass_str:7} {spa:10} {r['total_wall_seconds']:<8.2f} {funnel}{tag}"
        )

    if report["forks"]:
        lines.append("\n--- Patch vs. Rewrite Fork Comparisons (Shared Prefix Counted Once) ---")
        for fk in report["forks"]:
            lines.append(
                f"Parent {fk['parent_checkpoint_id']} (digest {str(fk['parent_artifact_digest'])[:12]}): "
                f"prefix=${fk['shared_prefix_usd']:.4f}, combined_portfolio=${fk['combined_portfolio_usd']:.4f}"
            )
            for b in fk["branches"]:
                lines.append(
                    f"  - {b['strategy']:12} | {b['model_config_id']:22} | shipped={b['shipped_final']} | "
                    f"m3_migration={b['m3_migration_passed']} | branch_usd=${b['branch_usd']:.4f}"
                )
    return "\n".join(lines)
