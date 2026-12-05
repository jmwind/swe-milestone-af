# SWE-Milestone-AF

A **Docker-free, zero-dependency** local-first benchmark CLI and interactive Results Viewer for comparing product stacks (`framework=none` vs. pinned frameworks), models, coding harnesses (`raw`, `pi`, `pi-autoresearch`), and change strategies (`evolve`, `rewrite`, `patch-fork`, `rewrite-fork`) across sequential software releases.

## Key Properties

- **Zero dependencies for local isolation**: Runs cleanly on bare metal or inside a sandbox using Python 3.10+ stdlib only (`sqlite3`, `http.server`, `subprocess`, `tarfile`). No Docker daemon or third-party packages required to install, calibrate, run, replay, or view results.
- **Pluggable runtime seam**: Ships with a zero-dep `bare-metal` isolated workspace runtime and a `gondolin` adapter seam ready to plug in when Gondolin + `krun`/`qemu` is installed.
- **Durable SQLite WAL ledger**: Persists all campaigns, trials, attempts, frozen checkpoints, append-only verdicts, and content-addressed artifacts outside the repository (`~/Library/Application Support/swe-milestone-af` on macOS, `~/.local/share/swe-milestone-af` on Linux, or `--home` / `SWE_MILESTONE_AF_HOME`).
- **Interactive Results Viewer**: Launch a live local web UI (`view`) or export a self-contained offline HTML dashboard (`report --html`) with multi-dimension filters, milestone survival funnels, cost-per-accepted-release charts, patch vs. rewrite fork comparisons, and per-trial evidence drill-down.

## Quickstart

```bash
# 1. Check host prerequisites (no Docker or API keys needed)
./bin/swe-milestone-af doctor

# 2. Run credential-free calibration on Room List Micro (proves passing lineage + M3 migration bug detection)
./bin/swe-milestone-af calibrate

# 3. Plan & run a crossed matrix (multiple framework revisions, models, harnesses)
./bin/swe-milestone-af plan \
  --name demo-matrix \
  --pack room-list-micro \
  --frameworks none@platform-py3,micro-af@0.1.0,micro-af@0.2.0 \
  --models fixture-oracle,fixture-challenger,fixture-m3-migration-bug \
  --harnesses fixture-raw@v1,fixture-pi@v1,fixture-autoresearch@v2

./bin/swe-milestone-af run --campaign demo-matrix

# 4. View results in the interactive browser dashboard (or export standalone HTML)
./bin/swe-milestone-af report --html ./results.html
./bin/swe-milestone-af view
```

## Everyday Operator Commands

| Command | Purpose |
| --- | --- |
| `doctor` | Probe OS, arch, Python, bare-metal runtime, Gondolin, Pi, Node/Playwright, and provider env keys. |
| `calibrate` | Credential-free calibration on `room-list-micro` (passing + deliberate M3 migration failure). |
| `register <manifest.json>` | Add new framework revisions, models, or harnesses with zero schema changes. |
| `plan` | Freeze an immutable campaign plan and generate deterministic trial IDs (idempotent). |
| `run` | Atomically claim and execute planned or interrupted trials (safe across multiple coordinators). |
| `status` | Inspect campaign and trial lifecycle states directly from SQLite. |
| `fork` | Fork an accepted M2 checkpoint into paired `patch-fork` vs. `rewrite-fork` M3 trials. |
| `replay` | Regrade a frozen checkpoint or exported `.tar.gz` run bundle with zero model calls. |
| `export-run` | Export a single trial + its artifacts for independent reproduction on another machine. |
| `report` | Print CLI comparison table, or export `--jsonl`, `--csv`, `--html`, or `--json`. |
| `view` | Serve the live SQLite-backed Results Viewer at `http://127.0.0.1:8765`. |
| `backup` / `restore` | Create and verify consistent SQLite online backups + all referenced artifacts. |

## Measured Limits & Unverified Components

- **Verified on Apple Silicon macOS (bare metal & sandbox)**: `doctor`, `calibrate`, `room-list-micro` M0–M3 grading & M2→M3 migration, crossed matrix, concurrent multi-worker claiming, worker kill/resume, SQLite WAL online backup/restore, portable run bundle replay, and static/live HTML Results Viewer.
- **Unverified on this host**: Gondolin microVM guest boot (`gondolin` not installed), live `pi` CLI / `pi-autoresearch` execution (`pi` not installed), `room-list-web` Playwright browser grading (`playwright` not installed; trials automatically record as `skipped` with reason rather than losses), and live paid provider API calls (adapter code included for OpenAI, Anthropic, and Google Gemini via stdlib HTTP).
