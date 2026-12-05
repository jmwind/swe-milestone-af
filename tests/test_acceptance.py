"""Comprehensive acceptance test suite covering all 6 delivery increments of SWE-Milestone-AF."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from swe_milestone_af.db import Ledger
from swe_milestone_af.engine import (
    execute_trial,
    export_trial_bundle,
    fork_from_checkpoint,
    plan_campaign,
    regrade_exported_bundle,
    replay_checkpoint,
    run_calibrate,
    run_campaign,
    run_doctor,
)
from swe_milestone_af.registry import register_from_manifest, sync_builtins_to_ledger
from swe_milestone_af.reporting import build_report_data, export_csv, export_jsonl, format_text_report
from swe_milestone_af.viewer import write_html_report


class AcceptanceSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="swe-af-test-")
        self.home = Path(self.tmp.name) / "home"
        self.ledger = Ledger(self.home / "ledger.sqlite3", self.home / "artifacts")
        sync_builtins_to_ledger(self.ledger)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_foundation_doctor_calibrate_and_restart_persistence(self) -> None:
        """Increment 1: Doctor + credential-free calibration + restart coordinator shows identical results."""
        doc = run_doctor(self.ledger)
        self.assertFalse(doc["docker_required"])
        self.assertTrue(doc["runtimes"]["bare-metal"]["verified"])

        cal = run_calibrate(self.ledger, name="cal-1")
        self.assertEqual(cal["trials_run"], 6)

        # Restart coordinator (brand new Ledger instance pointing to same SQLite DB)
        restarted = Ledger(self.home / "ledger.sqlite3", self.home / "artifacts")
        report = build_report_data(restarted, campaign_id="cal-1")
        self.assertEqual(len(report["trials"]), 6)

        # Oracle trials pass M0..M3; m3-migration-bug trials fail specifically at M3 migration
        oracle_trials = [t for t in report["trials"] if t["model_config_id"] == "fixture-oracle"]
        bug_trials = [t for t in report["trials"] if t["model_config_id"] == "fixture-m3-migration-bug"]
        self.assertEqual(len(oracle_trials), 3)
        self.assertTrue(all(t["shipped_final"] for t in oracle_trials))
        self.assertEqual(len(bug_trials), 3)
        self.assertTrue(all(not t["shipped_final"] for t in bug_trials))
        for bt in bug_trials:
            self.assertEqual(bt["stage_outcomes"]["M2"]["status"], "accepted")
            self.assertEqual(bt["stage_outcomes"]["M3"]["status"], "failed")
            self.assertEqual(bt["stage_outcomes"]["M3"]["migration_passed"], 0)
            # Confirm fresh M3 name-sort test PASSED while M2->M3 migration FAILED
            m3_cp = [c for c in bt["checkpoints"] if c["milestone_id"] == "M3"][0]
            reqs = {r["id"]: r["passed"] for r in m3_cp["verdicts"][-1]["requirements"]}
            self.assertTrue(reqs["M3.name_sort_case_insensitive_tie_and_persist"])
            self.assertFalse(reqs["M3.migration_from_real_m2_artifact"])

    def test_02_honest_raw_failure_and_crossed_matrix(self) -> None:
        """Increment 2 & 3: Honest malformed failure recorded + crossed matrix with multiple framework revisions + skipped unsupported pack."""
        # Plan twice with same spec -> idempotent trial IDs
        p1 = plan_campaign(
            self.ledger,
            name="matrix-1",
            pack_id="room-list-micro",
            frameworks=["none@platform-py3", "micro-af@0.1.0", "micro-af@0.2.0", "expo-exact@0.1.0"],
            models=["fixture-oracle", "fixture-challenger", "fixture-malformed"],
            harnesses=["fixture-raw@v1", "fixture-pi@v1", "fixture-autoresearch@v2"],
            strategies=["evolve"],
            seeds=[42],
        )
        p2 = plan_campaign(
            self.ledger,
            name="matrix-1",
            pack_id="room-list-micro",
            frameworks=["none@platform-py3", "micro-af@0.1.0", "micro-af@0.2.0", "expo-exact@0.1.0"],
            models=["fixture-oracle", "fixture-challenger", "fixture-malformed"],
            harnesses=["fixture-raw@v1", "fixture-pi@v1", "fixture-autoresearch@v2"],
            strategies=["evolve"],
            seeds=[42],
        )
        self.assertEqual(p1["trial_ids"], p2["trial_ids"])
        self.assertFalse(p2["created"])
        # expo-exact@0.1.0 does not support room-list-micro -> skipped, never counted as losses
        self.assertEqual(p1["skipped_count"], 9)

        # Conflicting plan with same name fails cleanly unless allow_new_revision=True
        with self.assertRaises(ValueError):
            plan_campaign(
                self.ledger,
                name="matrix-1",
                pack_id="room-list-micro",
                frameworks=["none@platform-py3"],
                models=["fixture-oracle"],
                harnesses=["fixture-raw@v1"],
            )

        run_campaign(self.ledger, campaign_id="matrix-1")
        report = build_report_data(self.ledger, campaign_id="matrix-1")
        # Verify malformed raw failures are recorded with zero acceptances -> "unreached"
        mal_rows = [r for r in report["comparison"] if r["model_config_id"] == "fixture-malformed" and r["denominator"] > 0]
        self.assertTrue(len(mal_rows) > 0)
        self.assertTrue(all(r["spend_per_accepted_usd"] == "unreached" for r in mal_rows))

        # Verify skipped expo-exact rows have denominator=0 and skipped>0
        skip_rows = [r for r in report["comparison"] if r["framework_release_id"] == "expo-exact@0.1.0"]
        self.assertTrue(len(skip_rows) > 0)
        self.assertTrue(all(r["denominator"] == 0 and r["skipped"] > 0 for r in skip_rows))

    def test_03_rewrite_and_migration_fork_shared_m2_digest(self) -> None:
        """Increment 4: Fork an accepted M2 checkpoint into patch-fork vs rewrite-fork and prove identical M2 digest."""
        plan_campaign(
            self.ledger,
            name="base-m2",
            pack_id="room-list-micro",
            frameworks=["none@platform-py3"],
            models=["fixture-challenger"],
            harnesses=["fixture-raw@v1"],
            milestones=["M0", "M1", "M2"],
        )
        run_campaign(self.ledger, campaign_id="base-m2")
        m2_cp = self.ledger.query_one("SELECT * FROM checkpoints WHERE milestone_id = 'M2' LIMIT 1")
        self.assertIsNotNone(m2_cp)

        fork_plan = fork_from_checkpoint(
            self.ledger,
            parent_checkpoint_id=m2_cp["checkpoint_id"],
            campaign_name="fork-m3",
            models=["fixture-oracle", "fixture-m3-migration-bug"],
            strategies=["patch-fork", "rewrite-fork"],
        )
        run_campaign(self.ledger, campaign_id=fork_plan["campaign_id"])

        report = build_report_data(self.ledger)
        self.assertEqual(len(report["forks"]), 1)
        fk = report["forks"][0]
        self.assertEqual(fk["parent_artifact_digest"], m2_cp["source_artifact_digest"])
        self.assertEqual(len(fk["branches"]), 4)
        # Prove all 4 M3 checkpoints recorded the exact same prior M2 artifact digest
        fork_cps = self.ledger.query_all(
            "SELECT prior_artifact_digest FROM checkpoints WHERE milestone_id = 'M3'"
        )
        self.assertEqual(len(fork_cps), 4)
        self.assertTrue(all(c["prior_artifact_digest"] == m2_cp["source_artifact_digest"] for c in fork_cps))

    def test_04_lifecycle_kill_resume_backup_restore_and_manifest_ext(self) -> None:
        """Increment 5: Interrupt mid-trial, resume preserving prior attempts, backup & restore on new path, add manifest entry."""
        # Add custom framework + model via manifest without schema modification
        counts = register_from_manifest(self.ledger, ROOT / "examples" / "custom_manifest.json")
        self.assertEqual(counts["frameworks"], 1)
        self.assertEqual(counts["models"], 1)

        plan_campaign(
            self.ledger,
            name="life-1",
            pack_id="room-list-micro",
            frameworks=["micro-af@0.3.0-rc1"],
            models=["custom-fixture-fast"],
            harnesses=["fixture-autoresearch@v2"],
        )
        # Simulate worker interruption after M1
        trial = self.ledger.claim_next_trial(worker_id="worker-A", campaign_id="life-1")
        self.assertIsNotNone(trial)
        # Another coordinator trying to claim gets None (no double claim!)
        self.assertIsNone(self.ledger.claim_next_trial(worker_id="worker-B", campaign_id="life-1"))

        res1 = execute_trial(self.ledger, trial, worker_id="worker-A", interrupt_after_milestone="M1")
        self.assertEqual(res1["status"], "interrupted")

        # Resume with a second coordinator -> finishes M2 and M3 while keeping M0 & M1 attempts intact!
        res2 = run_campaign(self.ledger, campaign_id="life-1")
        self.assertEqual(len(res2), 1)
        self.assertEqual(res2[0]["status"], "completed")
        atts = self.ledger.query_all("SELECT milestone_id FROM attempts WHERE trial_id = ?", (trial["trial_id"],))
        self.assertEqual([a["milestone_id"] for a in atts], ["M0", "M1", "M2", "M3"])

        # Online backup and restore to a completely different path
        backup_file = Path(self.tmp.name) / "backup.tar.gz"
        self.ledger.backup_to(backup_file)
        restored_home = Path(self.tmp.name) / "restored_home"
        restored_ledger, _ = Ledger.restore_from(backup_file, restored_home)

        orig_counts = self.ledger.query_one("SELECT COUNT(*) AS c FROM checkpoints")["c"]
        rest_counts = restored_ledger.query_one("SELECT COUNT(*) AS c FROM checkpoints")["c"]
        self.assertEqual(orig_counts, rest_counts)

    def test_05_independent_reproduction_replay_and_viewer_outputs(self) -> None:
        """Increment 6: Export portable run bundle, regrade offline without model call, and render HTML/CSV/JSONL viewer."""
        plan_campaign(
            self.ledger,
            name="repro-1",
            pack_id="room-list-micro",
            frameworks=["micro-af@0.2.0"],
            models=["fixture-oracle"],
            harnesses=["fixture-autoresearch@v2"],
        )
        run_campaign(self.ledger, campaign_id="repro-1")
        trial = self.ledger.query_one("SELECT trial_id FROM trials WHERE campaign_id = 'repro-1'")
        cp_m3 = self.ledger.query_one("SELECT checkpoint_id FROM checkpoints WHERE milestone_id = 'M3'")

        # Replay in local ledger appends a second verdict against the original artifact
        replay_checkpoint(self.ledger, cp_m3["checkpoint_id"])
        vcount = self.ledger.query_one(
            "SELECT COUNT(*) AS c FROM verdicts WHERE checkpoint_id = ?", (cp_m3["checkpoint_id"],)
        )["c"]
        self.assertEqual(vcount, 2)

        # Portable run bundle offline regrade
        bundle_path = Path(self.tmp.name) / "exported_run.tar.gz"
        export_trial_bundle(self.ledger, trial["trial_id"], bundle_path)
        regraded = regrade_exported_bundle(bundle_path)
        self.assertEqual(regraded["framework_release_id"], "micro-af@0.2.0")
        self.assertEqual(len(regraded["regraded_checkpoints"]), 4)
        self.assertTrue(all(c["passed"] for c in regraded["regraded_checkpoints"]))

        # Exports & interactive HTML Results Viewer
        data = build_report_data(self.ledger)
        txt = format_text_report(data)
        self.assertIn("micro-af@0.2.0", txt)
        jsonl_path = Path(self.tmp.name) / "out.jsonl"
        csv_path = Path(self.tmp.name) / "out.csv"
        html_path = Path(self.tmp.name) / "viewer.html"
        self.assertGreater(export_jsonl(data, jsonl_path), 0)
        self.assertGreater(export_csv(data, csv_path), 0)
        write_html_report(self.ledger, html_path)
        html = html_path.read_text(encoding="utf-8")
        self.assertIn("Agent-first framework versus bare model", html)
        self.assertIn("micro-af@0.2.0", html)
        self.assertIn("MILESTONE RETENTION", html)

    def test_06_cli_end_to_end_subprocess(self) -> None:
        """Smoke-test the actual CLI binary on bare metal with zero external dependencies."""
        cli_home = Path(self.tmp.name) / "cli_home"
        bin_path = str(ROOT / "bin" / "swe-milestone-af")
        r1 = subprocess.run([sys.executable, bin_path, "--home", str(cli_home), "doctor"], capture_output=True, text=True, check=True)
        self.assertIn('"docker_required": false', r1.stdout)
        r2 = subprocess.run([sys.executable, bin_path, "--home", str(cli_home), "calibrate"], capture_output=True, text=True, check=True)
        self.assertIn('"trials_run": 6', r2.stdout)
        html_out = Path(self.tmp.name) / "cli_report.html"
        subprocess.run(
            [sys.executable, bin_path, "--home", str(cli_home), "report", "--html", str(html_out)],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertTrue(html_out.exists())


if __name__ == "__main__":
    unittest.main()
