"""SQLite WAL ledger with schema migrations, atomic worker claims, and online backup."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .artifacts import ArtifactStore
from .hashing import canonical_json, sha256_file

SCHEMA_VERSION = 1

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "Initial SWE-Milestone-AF schema",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            description TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS artifacts (
            digest TEXT PRIMARY KEY,
            size_bytes INTEGER NOT NULL,
            format TEXT NOT NULL,
            kind TEXT NOT NULL,
            storage_relpath TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS framework_releases (
            release_id TEXT PRIMARY KEY,
            framework_key TEXT NOT NULL,
            version_label TEXT NOT NULL,
            resolved_digest TEXT NOT NULL,
            recipe_digest TEXT NOT NULL,
            supported_packs_json TEXT NOT NULL,
            supported_targets_json TEXT NOT NULL,
            recipe_json TEXT NOT NULL,
            registered_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS model_configs (
            model_config_id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            requested_model_id TEXT NOT NULL,
            supplied_revision TEXT,
            is_alias INTEGER NOT NULL DEFAULT 0,
            observed_at TEXT NOT NULL,
            is_fixture INTEGER NOT NULL DEFAULT 0,
            settings_json TEXT NOT NULL,
            config_digest TEXT NOT NULL,
            registered_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS harness_configs (
            harness_config_id TEXT PRIMARY KEY,
            harness_kind TEXT NOT NULL,
            harness_version TEXT NOT NULL,
            extension_version TEXT,
            tool_access TEXT NOT NULL,
            settings_json TEXT NOT NULL,
            config_digest TEXT NOT NULL,
            registered_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS campaigns (
            campaign_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            plan_digest TEXT NOT NULL,
            plan_json TEXT NOT NULL,
            is_calibration INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE(name, revision)
        );

        CREATE TABLE IF NOT EXISTS trials (
            trial_id TEXT PRIMARY KEY,
            campaign_id TEXT NOT NULL REFERENCES campaigns(campaign_id),
            pack_id TEXT NOT NULL,
            pack_digest TEXT NOT NULL,
            grader_digest TEXT NOT NULL,
            target_platform TEXT NOT NULL,
            runtime_backend TEXT NOT NULL,
            runtime_image_digest TEXT NOT NULL,
            framework_release_id TEXT NOT NULL REFERENCES framework_releases(release_id),
            model_config_id TEXT NOT NULL REFERENCES model_configs(model_config_id),
            harness_config_id TEXT NOT NULL REFERENCES harness_configs(harness_config_id),
            strategy TEXT NOT NULL,
            seed INTEGER NOT NULL,
            repeat_index INTEGER NOT NULL,
            parent_trial_id TEXT REFERENCES trials(trial_id),
            parent_checkpoint_id TEXT,
            milestones_json TEXT NOT NULL,
            status TEXT NOT NULL,
            skip_reason TEXT,
            claimed_by TEXT,
            claimed_at TEXT,
            heartbeat_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_trials_campaign ON trials(campaign_id);
        CREATE INDEX IF NOT EXISTS idx_trials_status ON trials(status);

        CREATE TABLE IF NOT EXISTS attempts (
            attempt_id TEXT PRIMARY KEY,
            trial_id TEXT NOT NULL REFERENCES trials(trial_id),
            milestone_id TEXT NOT NULL,
            attempt_index INTEGER NOT NULL,
            worker_id TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL,
            stop_reason TEXT,
            public_iterations INTEGER NOT NULL DEFAULT 0,
            iteration_log_json TEXT,
            actual_provider TEXT,
            returned_model_id TEXT,
            request_id TEXT,
            input_tokens INTEGER,
            output_tokens INTEGER,
            cache_read_tokens INTEGER,
            cache_write_tokens INTEGER,
            metering_source TEXT NOT NULL DEFAULT 'unknown',
            price_basis_json TEXT,
            derived_usd REAL,
            unknown_cost INTEGER NOT NULL DEFAULT 0,
            wall_seconds REAL,
            cold_setup_seconds REAL,
            warm_startup_seconds REAL,
            peak_memory_mb REAL,
            disk_footprint_mb REAL,
            human_minutes REAL NOT NULL DEFAULT 0.0,
            infra_error TEXT,
            conformance_json TEXT,
            evidence_artifact_digest TEXT REFERENCES artifacts(digest)
        );

        CREATE INDEX IF NOT EXISTS idx_attempts_trial ON attempts(trial_id, milestone_id);

        CREATE TABLE IF NOT EXISTS checkpoints (
            checkpoint_id TEXT PRIMARY KEY,
            trial_id TEXT NOT NULL REFERENCES trials(trial_id),
            attempt_id TEXT NOT NULL REFERENCES attempts(attempt_id),
            milestone_id TEXT NOT NULL,
            source_artifact_digest TEXT NOT NULL REFERENCES artifacts(digest),
            build_artifact_digest TEXT REFERENCES artifacts(digest),
            prior_checkpoint_id TEXT REFERENCES checkpoints(checkpoint_id),
            prior_artifact_digest TEXT REFERENCES artifacts(digest),
            selected_commit TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_checkpoints_trial ON checkpoints(trial_id, milestone_id);

        CREATE TABLE IF NOT EXISTS verdicts (
            verdict_id TEXT PRIMARY KEY,
            checkpoint_id TEXT NOT NULL REFERENCES checkpoints(checkpoint_id),
            milestone_id TEXT NOT NULL,
            evaluator_revision TEXT NOT NULL,
            grader_digest TEXT NOT NULL,
            passed INTEGER NOT NULL,
            mandatory_passed INTEGER NOT NULL,
            mandatory_total INTEGER NOT NULL,
            migration_passed INTEGER,
            requirements_json TEXT NOT NULL,
            performance_json TEXT NOT NULL,
            evidence_artifact_digest TEXT REFERENCES artifacts(digest),
            graded_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_verdicts_checkpoint ON verdicts(checkpoint_id, graded_at);

        CREATE TABLE IF NOT EXISTS environment_checks (
            check_id TEXT PRIMARY KEY,
            checked_at TEXT NOT NULL,
            host_os TEXT NOT NULL,
            host_arch TEXT NOT NULL,
            python_version TEXT NOT NULL,
            results_json TEXT NOT NULL
        );
        """,
    )
]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Ledger:
    """Host-local SQLite WAL database + content-addressed artifact store."""

    def __init__(self, db_path: Path, artifacts_dir: Path | None = None) -> None:
        self.db_path = db_path.resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir = (artifacts_dir or (self.db_path.parent / "artifacts")).resolve()
        self.artifacts = ArtifactStore(self.artifacts_dir)
        self._init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    @contextmanager
    def transaction(self, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;" if immediate else "BEGIN;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.transaction(immediate=True) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL,
                    description TEXT NOT NULL
                );
                """
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for version, desc, sql in MIGRATIONS:
                if version not in applied:
                    conn.executescript(sql)
                    conn.execute("BEGIN IMMEDIATE;")
                    conn.execute(
                        "INSERT OR IGNORE INTO schema_migrations(version, applied_at, description) VALUES (?, ?, ?)",
                        (version, utc_now(), desc),
                    )

    # --- Artifacts ---
    def record_artifact(
        self,
        digest: str,
        size_bytes: int,
        fmt: str,
        kind: str,
        storage_relpath: str,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO artifacts(digest, size_bytes, format, kind, storage_relpath, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (digest, size_bytes, fmt, kind, storage_relpath, canonical_json(metadata or {}), utc_now()),
            )
        return digest

    def store_directory_artifact(self, src_dir: Path, kind: str, metadata: dict[str, Any] | None = None) -> str:
        digest, size, rel = self.artifacts.put_directory(src_dir)
        return self.record_artifact(digest, size, "tar.gz", kind, rel, metadata)

    def store_json_artifact(self, obj: Any, kind: str, metadata: dict[str, Any] | None = None) -> str:
        digest, size, rel = self.artifacts.put_json(obj)
        return self.record_artifact(digest, size, "json", kind, rel, metadata)

    def store_text_artifact(self, text: str, kind: str, metadata: dict[str, Any] | None = None) -> str:
        digest, size, rel = self.artifacts.put_text(text)
        return self.record_artifact(digest, size, "text", kind, rel, metadata)

    def get_artifact(self, digest: str) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute("SELECT * FROM artifacts WHERE digest = ?", (digest,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def verify_artifacts(self) -> tuple[int, list[str]]:
        conn = self.connect()
        try:
            rows = conn.execute("SELECT digest, storage_relpath FROM artifacts").fetchall()
        finally:
            conn.close()
        missing_or_corrupt: list[str] = []
        for row in rows:
            if not self.artifacts.verify(row["digest"], row["storage_relpath"]):
                missing_or_corrupt.append(row["digest"])
        return len(rows), missing_or_corrupt

    # --- Registries ---
    def register_framework_release(
        self,
        release_id: str,
        framework_key: str,
        version_label: str,
        resolved_digest: str,
        recipe_digest: str,
        supported_packs: list[str],
        supported_targets: list[str],
        recipe: dict[str, Any],
    ) -> None:
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT resolved_digest, recipe_digest FROM framework_releases WHERE release_id = ?",
                (release_id,),
            ).fetchone()
            if existing:
                if existing["resolved_digest"] != resolved_digest or existing["recipe_digest"] != recipe_digest:
                    raise ValueError(
                        f"Framework release '{release_id}' already exists with different digest; "
                        "register a new version label instead of mutating history."
                    )
                return
            conn.execute(
                """
                INSERT INTO framework_releases(
                    release_id, framework_key, version_label, resolved_digest, recipe_digest,
                    supported_packs_json, supported_targets_json, recipe_json, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    release_id,
                    framework_key,
                    version_label,
                    resolved_digest,
                    recipe_digest,
                    canonical_json(supported_packs),
                    canonical_json(supported_targets),
                    canonical_json(recipe),
                    utc_now(),
                ),
            )

    def register_model_config(
        self,
        model_config_id: str,
        provider: str,
        requested_model_id: str,
        supplied_revision: str | None,
        is_alias: bool,
        observed_at: str,
        is_fixture: bool,
        settings: dict[str, Any],
        config_digest: str,
    ) -> None:
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT config_digest FROM model_configs WHERE model_config_id = ?",
                (model_config_id,),
            ).fetchone()
            if existing:
                if existing["config_digest"] != config_digest:
                    raise ValueError(
                        f"Model config '{model_config_id}' already exists with different digest; "
                        "use a distinct model_config_id."
                    )
                return
            conn.execute(
                """
                INSERT INTO model_configs(
                    model_config_id, provider, requested_model_id, supplied_revision,
                    is_alias, observed_at, is_fixture, settings_json, config_digest, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    model_config_id,
                    provider,
                    requested_model_id,
                    supplied_revision,
                    1 if is_alias else 0,
                    observed_at,
                    1 if is_fixture else 0,
                    canonical_json(settings),
                    config_digest,
                    utc_now(),
                ),
            )

    def register_harness_config(
        self,
        harness_config_id: str,
        harness_kind: str,
        harness_version: str,
        extension_version: str | None,
        tool_access: str,
        settings: dict[str, Any],
        config_digest: str,
    ) -> None:
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT config_digest FROM harness_configs WHERE harness_config_id = ?",
                (harness_config_id,),
            ).fetchone()
            if existing:
                if existing["config_digest"] != config_digest:
                    raise ValueError(
                        f"Harness config '{harness_config_id}' already exists with different digest."
                    )
                return
            conn.execute(
                """
                INSERT INTO harness_configs(
                    harness_config_id, harness_kind, harness_version, extension_version,
                    tool_access, settings_json, config_digest, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    harness_config_id,
                    harness_kind,
                    harness_version,
                    extension_version,
                    tool_access,
                    canonical_json(settings),
                    config_digest,
                    utc_now(),
                ),
            )

    # --- Campaigns & Trials ---
    def create_or_get_campaign(
        self,
        name: str,
        plan_digest: str,
        plan: dict[str, Any],
        is_calibration: bool = False,
        allow_new_revision: bool = False,
    ) -> tuple[str, int, bool]:
        """Return (campaign_id, revision, created).

        Idempotent if same name & same plan_digest.
        Raises ValueError if same name & different plan_digest unless allow_new_revision=True.
        """
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT campaign_id, revision, plan_digest FROM campaigns WHERE name = ? ORDER BY revision DESC",
                (name,),
            ).fetchall()
            if rows:
                latest = rows[0]
                if latest["plan_digest"] == plan_digest:
                    return latest["campaign_id"], latest["revision"], False
                if not allow_new_revision:
                    raise ValueError(
                        f"Campaign '{name}' already exists with a different plan digest "
                        f"({latest['plan_digest'][:12]} != {plan_digest[:12]}). "
                        "Use --new-revision or a new campaign name."
                    )
                rev = int(latest["revision"]) + 1
                cid = f"{name}@rev{rev}"
            else:
                rev = 1
                cid = name
            conn.execute(
                """
                INSERT INTO campaigns(campaign_id, name, revision, plan_digest, plan_json, is_calibration, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, name, rev, plan_digest, canonical_json(plan), 1 if is_calibration else 0, utc_now()),
            )
            return cid, rev, True

    def insert_trial_if_missing(self, trial: dict[str, Any]) -> bool:
        now = utc_now()
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO trials(
                    trial_id, campaign_id, pack_id, pack_digest, grader_digest,
                    target_platform, runtime_backend, runtime_image_digest,
                    framework_release_id, model_config_id, harness_config_id,
                    strategy, seed, repeat_index, parent_trial_id, parent_checkpoint_id,
                    milestones_json, status, skip_reason, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trial["trial_id"],
                    trial["campaign_id"],
                    trial["pack_id"],
                    trial["pack_digest"],
                    trial["grader_digest"],
                    trial["target_platform"],
                    trial["runtime_backend"],
                    trial["runtime_image_digest"],
                    trial["framework_release_id"],
                    trial["model_config_id"],
                    trial["harness_config_id"],
                    trial["strategy"],
                    trial["seed"],
                    trial["repeat_index"],
                    trial.get("parent_trial_id"),
                    trial.get("parent_checkpoint_id"),
                    canonical_json(trial["milestones"]),
                    trial["status"],
                    trial.get("skip_reason"),
                    now,
                    now,
                ),
            )
            return cur.rowcount > 0

    def claim_next_trial(
        self,
        worker_id: str,
        campaign_id: str | None = None,
        trial_id: str | None = None,
        include_interrupted: bool = True,
    ) -> dict[str, Any] | None:
        """Atomically claim one planned (or interrupted) trial so two workers never collide."""
        statuses = ("planned", "interrupted") if include_interrupted else ("planned",)
        placeholders = ",".join("?" for _ in statuses)
        now = utc_now()
        with self.transaction(immediate=True) as conn:
            clauses = [f"status IN ({placeholders})"]
            params: list[Any] = list(statuses)
            if campaign_id:
                clauses.append("campaign_id = ?")
                params.append(campaign_id)
            if trial_id:
                clauses.append("trial_id = ?")
                params.append(trial_id)
            where_sql = " AND ".join(clauses)
            row = conn.execute(
                f"SELECT * FROM trials WHERE {where_sql} ORDER BY created_at ASC, trial_id ASC LIMIT 1",
                params,
            ).fetchone()
            if not row:
                return None
            cur = conn.execute(
                """
                UPDATE trials
                SET status = 'running', claimed_by = ?, claimed_at = ?, heartbeat_at = ?, updated_at = ?
                WHERE trial_id = ? AND status IN ({})
                """.format(placeholders),
                [worker_id, now, now, now, row["trial_id"], *statuses],
            )
            if cur.rowcount != 1:
                return None
            updated = conn.execute("SELECT * FROM trials WHERE trial_id = ?", (row["trial_id"],)).fetchone()
            return dict(updated) if updated else None

    def update_trial_status(
        self,
        trial_id: str,
        status: str,
        skip_reason: str | None = None,
        clear_claim: bool = False,
    ) -> None:
        now = utc_now()
        with self.transaction() as conn:
            if clear_claim:
                conn.execute(
                    """
                    UPDATE trials
                    SET status = ?, skip_reason = COALESCE(?, skip_reason),
                        claimed_by = NULL, heartbeat_at = ?, updated_at = ?
                    WHERE trial_id = ?
                    """,
                    (status, skip_reason, now, now, trial_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE trials
                    SET status = ?, skip_reason = COALESCE(?, skip_reason),
                        heartbeat_at = ?, updated_at = ?
                    WHERE trial_id = ?
                    """,
                    (status, skip_reason, now, now, trial_id),
                )

    def mark_stale_running_interrupted(self, campaign_id: str | None = None) -> int:
        """Mark running trials/attempts as interrupted (e.g. after a killed worker)."""
        now = utc_now()
        with self.transaction() as conn:
            if campaign_id:
                trial_ids = [
                    r["trial_id"]
                    for r in conn.execute(
                        "SELECT trial_id FROM trials WHERE campaign_id = ? AND status = 'running'",
                        (campaign_id,),
                    ).fetchall()
                ]
            else:
                trial_ids = [
                    r["trial_id"]
                    for r in conn.execute("SELECT trial_id FROM trials WHERE status = 'running'").fetchall()
                ]
            for tid in trial_ids:
                conn.execute(
                    """
                    UPDATE attempts
                    SET status = 'interrupted', stop_reason = COALESCE(stop_reason, 'worker_terminated'),
                        finished_at = COALESCE(finished_at, ?)
                    WHERE trial_id = ? AND status = 'running'
                    """,
                    (now, tid),
                )
                conn.execute(
                    """
                    UPDATE trials
                    SET status = 'interrupted', claimed_by = NULL, updated_at = ?
                    WHERE trial_id = ? AND status = 'running'
                    """,
                    (now, tid),
                )
            return len(trial_ids)

    # --- Attempts, Checkpoints, Verdicts ---
    def next_attempt_index(self, trial_id: str, milestone_id: str) -> int:
        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(attempt_index), 0) AS m FROM attempts WHERE trial_id = ? AND milestone_id = ?",
                (trial_id, milestone_id),
            ).fetchone()
            return int(row["m"]) + 1
        finally:
            conn.close()

    def start_attempt(self, attempt_id: str, trial_id: str, milestone_id: str, attempt_index: int, worker_id: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO attempts(attempt_id, trial_id, milestone_id, attempt_index, worker_id, started_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'running')
                """,
                (attempt_id, trial_id, milestone_id, attempt_index, worker_id, utc_now()),
            )

    def finish_attempt(self, attempt_id: str, fields: dict[str, Any]) -> None:
        allowed = {
            "finished_at",
            "status",
            "stop_reason",
            "public_iterations",
            "iteration_log_json",
            "actual_provider",
            "returned_model_id",
            "request_id",
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "metering_source",
            "price_basis_json",
            "derived_usd",
            "unknown_cost",
            "wall_seconds",
            "cold_setup_seconds",
            "warm_startup_seconds",
            "peak_memory_mb",
            "disk_footprint_mb",
            "human_minutes",
            "infra_error",
            "conformance_json",
            "evidence_artifact_digest",
        }
        updates = {k: v for k, v in fields.items() if k in allowed}
        updates.setdefault("finished_at", utc_now())
        sets = ", ".join(f"{k} = ?" for k in updates.keys())
        params = list(updates.values()) + [attempt_id]
        with self.transaction() as conn:
            conn.execute(f"UPDATE attempts SET {sets} WHERE attempt_id = ?", params)

    def record_checkpoint(
        self,
        checkpoint_id: str,
        trial_id: str,
        attempt_id: str,
        milestone_id: str,
        source_artifact_digest: str,
        build_artifact_digest: str | None = None,
        prior_checkpoint_id: str | None = None,
        prior_artifact_digest: str | None = None,
        selected_commit: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO checkpoints(
                    checkpoint_id, trial_id, attempt_id, milestone_id,
                    source_artifact_digest, build_artifact_digest,
                    prior_checkpoint_id, prior_artifact_digest, selected_commit, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    trial_id,
                    attempt_id,
                    milestone_id,
                    source_artifact_digest,
                    build_artifact_digest,
                    prior_checkpoint_id,
                    prior_artifact_digest,
                    selected_commit,
                    utc_now(),
                ),
            )

    def record_verdict(
        self,
        verdict_id: str,
        checkpoint_id: str,
        milestone_id: str,
        evaluator_revision: str,
        grader_digest: str,
        passed: bool,
        mandatory_passed: int,
        mandatory_total: int,
        migration_passed: bool | None,
        requirements: list[dict[str, Any]],
        performance: dict[str, Any],
        evidence_artifact_digest: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO verdicts(
                    verdict_id, checkpoint_id, milestone_id, evaluator_revision, grader_digest,
                    passed, mandatory_passed, mandatory_total, migration_passed,
                    requirements_json, performance_json, evidence_artifact_digest, graded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    verdict_id,
                    checkpoint_id,
                    milestone_id,
                    evaluator_revision,
                    grader_digest,
                    1 if passed else 0,
                    mandatory_passed,
                    mandatory_total,
                    None if migration_passed is None else (1 if migration_passed else 0),
                    canonical_json(requirements),
                    canonical_json(performance),
                    evidence_artifact_digest,
                    utc_now(),
                ),
            )

    def record_environment_check(self, check_id: str, host_os: str, host_arch: str, py_ver: str, results: dict[str, Any]) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO environment_checks(check_id, checked_at, host_os, host_arch, python_version, results_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (check_id, utc_now(), host_os, host_arch, py_ver, canonical_json(results)),
            )

    # --- Queries ---
    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = self.connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        conn = self.connect()
        try:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # --- Online Backup & Restore ---
    def backup_to(self, output_bundle: Path) -> dict[str, Any]:
        """Create a consistent SQLite online backup + all referenced artifacts as a .tar.gz bundle."""
        output_bundle = output_bundle.expanduser().resolve()
        output_bundle.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="swe-af-backup-") as tmp:
            tmp_dir = Path(tmp)
            db_copy = tmp_dir / "ledger.sqlite3"
            src = self.connect()
            dst = sqlite3.connect(str(db_copy))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()

            # Read artifact list from the consistent snapshot
            snap = sqlite3.connect(str(db_copy))
            snap.row_factory = sqlite3.Row
            try:
                art_rows = [dict(r) for r in snap.execute("SELECT digest, storage_relpath FROM artifacts").fetchall()]
            finally:
                snap.close()

            manifest = {
                "schema_version": SCHEMA_VERSION,
                "created_at": utc_now(),
                "db_sha256": sha256_file(db_copy),
                "artifact_count": len(art_rows),
                "artifacts": [r["digest"] for r in art_rows],
            }
            manifest_path = tmp_dir / "backup_manifest.json"
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")

            with tarfile.open(output_bundle, "w:gz") as tf:
                tf.add(db_copy, arcname="ledger.sqlite3")
                tf.add(manifest_path, arcname="backup_manifest.json")
                for row in art_rows:
                    art_file = self.artifacts.path_for(row["storage_relpath"])
                    if art_file.exists():
                        tf.add(art_file, arcname=f"artifacts/{row['storage_relpath']}")

            return manifest

    @classmethod
    def restore_from(cls, bundle_path: Path, target_home: Path) -> tuple["Ledger", dict[str, Any]]:
        """Restore a backup bundle to a fresh target directory and verify integrity."""
        bundle_path = bundle_path.expanduser().resolve()
        target_home = target_home.expanduser().resolve()
        target_home.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bundle_path, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                dest = (target_home / member.name).resolve()
                if not str(dest).startswith(str(target_home) + os.sep):
                    raise ValueError(f"Unsafe archive member: {member.name}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is not None:
                    dest.write_bytes(src.read())

        manifest = json.loads((target_home / "backup_manifest.json").read_text(encoding="utf-8"))
        db_file = target_home / "ledger.sqlite3"
        if sha256_file(db_file) != manifest["db_sha256"]:
            raise ValueError("Restored ledger.sqlite3 checksum mismatch!")
        ledger = cls(db_file, target_home / "artifacts")
        total, corrupt = ledger.verify_artifacts()
        if corrupt:
            raise ValueError(f"Restored backup has {len(corrupt)} missing or corrupt artifacts.")
        return ledger, {"restored_artifacts": total, "manifest": manifest}
