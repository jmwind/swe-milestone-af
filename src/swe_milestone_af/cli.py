"""Command-line interface for SWE-Milestone-AF."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .db import Ledger
from .engine import (
    export_trial_bundle,
    fork_from_checkpoint,
    plan_campaign,
    regrade_exported_bundle,
    replay_checkpoint,
    run_calibrate,
    run_campaign,
    run_doctor,
)
from .paths import resolve_paths
from .registry import register_from_manifest, sync_builtins_to_ledger
from .reporting import build_report_data, export_csv, export_jsonl, format_text_report
from .viewer import serve_viewer, write_html_report


def _ledger_from_args(args: argparse.Namespace) -> Ledger:
    _, db_file, art_dir = resolve_paths(home=args.home, db_path=args.db)
    ledger = Ledger(db_file, art_dir)
    sync_builtins_to_ledger(ledger)
    return ledger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="swe-milestone-af",
        description="Docker-free benchmark CLI for sequential software evolution across frameworks, models, harnesses, and strategies.",
    )
    parser.add_argument("--home", help="Override durable state directory (default: per-user app data dir)")
    parser.add_argument("--db", help="Explicit SQLite ledger path override")
    sub = parser.add_subparsers(dest="command", required=True)

    # doctor
    sub.add_parser("doctor", help="Check host prerequisites without Docker or model keys")

    # calibrate
    p_cal = sub.add_parser("calibrate", help="Run credential-free calibration on Room List Micro")
    p_cal.add_argument("--name", default="calibration", help="Calibration campaign name")

    # register
    p_reg = sub.add_parser("register", help="Register frameworks, models, or harnesses from a JSON manifest")
    p_reg.add_argument("manifest", help="Path to JSON manifest file")

    # plan
    p_plan = sub.add_parser("plan", help="Plan an immutable campaign matrix with deterministic trial IDs")
    p_plan.add_argument("--name", required=True, help="Campaign name")
    p_plan.add_argument("--pack", default="room-list-micro", help="Task pack ID")
    p_plan.add_argument("--frameworks", required=True, help="Comma-separated framework release IDs (e.g. none@platform-py3,micro-af@0.1.0)")
    p_plan.add_argument("--models", required=True, help="Comma-separated model config IDs")
    p_plan.add_argument("--harnesses", required=True, help="Comma-separated harness config IDs")
    p_plan.add_argument("--strategies", default="evolve", help="Comma-separated strategies (evolve,rewrite)")
    p_plan.add_argument("--seeds", default="1", help="Comma-separated integer seeds")
    p_plan.add_argument("--repeats", type=int, default=1, help="Independent repeats per cell")
    p_plan.add_argument("--runtime", default="bare-metal", help="Runtime backend (bare-metal, gondolin)")
    p_plan.add_argument("--new-revision", action="store_true", help="Create explicit new revision if campaign name exists with different plan")

    # run
    p_run = sub.add_parser("run", help="Run or resume planned/interrupted trials")
    p_run.add_argument("--campaign", help="Filter to a specific campaign ID")
    p_run.add_argument("--trial", help="Run a single trial ID")
    p_run.add_argument("--max-trials", type=int, help="Maximum trials to run in this worker invocation")
    p_run.add_argument("--recover-stale", action="store_true", help="Mark stale running trials as interrupted before resuming")

    # status
    p_stat = sub.add_parser("status", help="Show campaign and trial lifecycle status from SQLite")
    p_stat.add_argument("--campaign", help="Filter by campaign ID")

    # fork
    p_fork = sub.add_parser("fork", help="Fork an accepted M2 checkpoint into patch-fork vs rewrite-fork M3 trials")
    p_fork.add_argument("--checkpoint", required=True, help="Accepted parent checkpoint ID (e.g. M2)")
    p_fork.add_argument("--name", required=True, help="Campaign name for the fork comparison")
    p_fork.add_argument("--models", help="Comma-separated model config IDs (defaults to parent model)")
    p_fork.add_argument("--harnesses", help="Comma-separated harness config IDs (defaults to parent harness)")
    p_fork.add_argument("--strategies", default="patch-fork,rewrite-fork", help="Comma-separated fork strategies")

    # replay
    p_rep = sub.add_parser("replay", help="Regrade a frozen checkpoint or exported run bundle without any model call")
    p_rep.add_argument("--checkpoint", help="Checkpoint ID in local ledger to regrade")
    p_rep.add_argument("--bundle", help="Path to an exported .tar.gz run bundle to regrade offline")

    # export-run
    p_exp = sub.add_parser("export-run", help="Export one trial and its artifacts as a portable .tar.gz bundle")
    p_exp.add_argument("--trial", required=True, help="Trial ID to export")
    p_exp.add_argument("--out", required=True, help="Output .tar.gz path")

    # report
    p_rpt = sub.add_parser("report", help="Generate offline comparison reports (CLI table, JSONL, CSV, or standalone HTML)")
    p_rpt.add_argument("--campaign", help="Filter to a specific campaign ID")
    p_rpt.add_argument("--exclude-fixtures", action="store_true", help="Exclude fixture provider runs")
    p_rpt.add_argument("--exclude-calibration", action="store_true", help="Exclude calibration campaigns")
    p_rpt.add_argument("--jsonl", help="Export trials as JSONL to path")
    p_rpt.add_argument("--csv", help="Export comparison matrix as CSV to path")
    p_rpt.add_argument("--html", help="Export self-contained interactive HTML results viewer to path")
    p_rpt.add_argument("--json", action="store_true", help="Print full report payload as JSON")

    # view
    p_view = sub.add_parser("view", help="Launch the interactive local Results Viewer in your browser")
    p_view.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_view.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_view.add_argument("--no-open", action="store_true", help="Do not automatically open browser")

    # backup / restore
    p_bk = sub.add_parser("backup", help="Create a consistent SQLite online backup + artifact bundle")
    p_bk.add_argument("--out", required=True, help="Output backup .tar.gz path")

    p_rs = sub.add_parser("restore", help="Restore a backup bundle to a target directory and verify integrity")
    p_rs.add_argument("--bundle", required=True, help="Backup .tar.gz path")
    p_rs.add_argument("--target", required=True, help="Target home directory")

    args = parser.parse_args(argv)

    if args.command == "restore":
        _, info = Ledger.restore_from(Path(args.bundle), Path(args.target))
        print(json.dumps(info, indent=2))
        return 0

    if args.command == "replay" and args.bundle:
        res = regrade_exported_bundle(Path(args.bundle))
        print(json.dumps(res, indent=2))
        return 0

    ledger = _ledger_from_args(args)

    if args.command == "doctor":
        print(json.dumps(run_doctor(ledger), indent=2))
        return 0

    if args.command == "calibrate":
        print(json.dumps(run_calibrate(ledger, name=args.name), indent=2))
        return 0

    if args.command == "register":
        counts = register_from_manifest(ledger, Path(args.manifest))
        print(json.dumps({"registered": counts}, indent=2))
        return 0

    if args.command == "plan":
        res = plan_campaign(
            ledger=ledger,
            name=args.name,
            pack_id=args.pack,
            frameworks=[x.strip() for x in args.frameworks.split(",") if x.strip()],
            models=[x.strip() for x in args.models.split(",") if x.strip()],
            harnesses=[x.strip() for x in args.harnesses.split(",") if x.strip()],
            strategies=[x.strip() for x in args.strategies.split(",") if x.strip()],
            seeds=[int(x.strip()) for x in args.seeds.split(",") if x.strip()],
            repeats=args.repeats,
            runtime_name=args.runtime,
            allow_new_revision=args.new_revision,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "run":
        if args.recover_stale:
            recovered = ledger.mark_stale_running_interrupted(campaign_id=args.campaign)
            print(f"Recovered {recovered} stale running trial(s) to interrupted.", file=sys.stderr)
        res = run_campaign(ledger, campaign_id=args.campaign, trial_id=args.trial, max_trials=args.max_trials)
        print(json.dumps({"executed": len(res), "results": res}, indent=2))
        return 0

    if args.command == "status":
        where = "WHERE campaign_id = ?" if args.campaign else ""
        params = (args.campaign,) if args.campaign else ()
        rows = ledger.query_all(
            f"SELECT campaign_id, status, COUNT(*) AS count FROM trials {where} GROUP BY campaign_id, status ORDER BY campaign_id",
            params,
        )
        print(json.dumps({"ledger_db": str(ledger.db_path), "summary": rows}, indent=2))
        return 0

    if args.command == "fork":
        res = fork_from_checkpoint(
            ledger=ledger,
            parent_checkpoint_id=args.checkpoint,
            campaign_name=args.name,
            models=[x.strip() for x in args.models.split(",") if x.strip()] if args.models else None,
            harnesses=[x.strip() for x in args.harnesses.split(",") if x.strip()] if args.harnesses else None,
            strategies=[x.strip() for x in args.strategies.split(",") if x.strip()],
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.command == "replay":
        if not args.checkpoint:
            parser.error("replay requires --checkpoint <id> or --bundle <path>")
        print(json.dumps(replay_checkpoint(ledger, args.checkpoint), indent=2))
        return 0

    if args.command == "export-run":
        print(json.dumps(export_trial_bundle(ledger, args.trial, Path(args.out)), indent=2))
        return 0

    if args.command == "report":
        data = build_report_data(
            ledger,
            campaign_id=args.campaign,
            include_fixtures=not args.exclude_fixtures,
            include_calibration=not args.exclude_calibration,
        )
        if args.jsonl:
            n = export_jsonl(data, Path(args.jsonl))
            print(f"Exported {n} trial(s) to {args.jsonl}")
        if args.csv:
            n = export_csv(data, Path(args.csv))
            print(f"Exported {n} comparison row(s) to {args.csv}")
        if args.html:
            p = write_html_report(ledger, Path(args.html), campaign_id=args.campaign)
            print(f"Wrote interactive HTML results viewer to {p}")
        if args.json:
            print(json.dumps(data, indent=2))
        elif not (args.jsonl or args.csv or args.html):
            print(format_text_report(data))
        return 0

    if args.command == "view":
        serve_viewer(ledger, host=args.host, port=args.port, open_browser=not args.no_open)
        return 0

    if args.command == "backup":
        print(json.dumps(ledger.backup_to(Path(args.out)), indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
