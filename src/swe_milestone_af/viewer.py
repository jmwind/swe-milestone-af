"""Self-contained TUI-styled Terminal Results Viewer (btop / lazygit / k9s inspired)."""
from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .db import Ledger
from .reporting import build_report_data


def render_viewer_html(report_data: dict[str, Any], live_mode: bool = False) -> str:
    """Render an offline, single-file terminal TUI benchmark dashboard with keyboard navigation."""
    embedded_json = json.dumps(report_data, ensure_ascii=True).replace("</", "<\\/")
    mode_tag = "LIVE:SQLITE" if live_mode else "SNAPSHOT"
    refresh_btn = '<button class="tui-keybtn" onclick="refreshLive()">[r] refresh</button>' if live_mode else ""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>swe-milestone-af · TUI</title>
<style>
  :root {{
    --bg: #0c0f14;
    --pane: #10151d;
    --pane-hi: #161d28;
    --border: #2a3444;
    --border-active: #58a6ff;
    --fg: #e6edf3;
    --fg-2: #b1bac4;
    --dim: #6e7681;
    --cyan: #56d4dd;
    --blue: #79c0ff;
    --green: #3fb950;
    --amber: #e3b341;
    --red: #f85149;
    --magenta: #d2a8ff;
    --font: "JetBrains Mono", "SF Mono", "Fira Code", "Cascadia Code", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{ margin: 0; padding: 0; background: var(--bg); color: var(--fg); }}
  body {{
    font-family: var(--font);
    font-size: 12.5px;
    line-height: 1.5;
    font-variant-numeric: tabular-nums;
    -webkit-font-smoothing: antialiased;
    padding-bottom: 42px;
  }}

  /* Top tmux-style status bar */
  .tmux-top {{
    position: sticky; top: 0; z-index: 30;
    background: #141b24; border-bottom: 1px solid var(--border);
    padding: 0 16px; height: 34px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    white-space: nowrap; overflow-x: auto;
  }}
  .tmux-left {{ display: flex; align-items: center; gap: 10px; }}
  .tmux-session {{
    background: var(--cyan); color: #0b0f14; font-weight: 800;
    padding: 2px 8px; font-size: 11.5px; letter-spacing: 0.03em;
  }}
  .tmux-tabs {{ display: flex; align-items: center; gap: 4px; }}
  .tui-tab {{
    background: transparent; border: 1px solid transparent; color: var(--dim);
    font-family: var(--font); font-size: 12px; padding: 2px 9px; cursor: pointer;
  }}
  .tui-tab:hover {{ color: var(--fg); border-color: var(--border); }}
  .tui-tab.active {{ background: var(--pane-hi); color: var(--cyan); border-color: var(--cyan); font-weight: 700; }}
  .tmux-right {{ display: flex; align-items: center; gap: 12px; color: var(--dim); font-size: 11.5px; }}
  .live-pill {{ color: var(--green); font-weight: 700; }}
  .tui-keybtn {{
    background: transparent; border: 1px solid var(--border); color: var(--fg-2);
    font-family: var(--font); font-size: 11.5px; padding: 2px 8px; cursor: pointer;
  }}
  .tui-keybtn:hover {{ border-color: var(--cyan); color: var(--cyan); }}

  /* Main terminal viewport */
  .term {{ max-width: 1320px; margin: 0 auto; padding: 18px 18px 36px; }}

  /* Prompt Hero Banner */
  .hero {{
    margin-bottom: 20px; padding: 14px 16px;
    background: var(--pane); border: 1px solid var(--border);
    position: relative;
  }}
  .hero::before {{
    content: " README.md "; position: absolute; top: -9px; left: 12px;
    background: var(--bg); padding: 0 6px; color: var(--dim); font-size: 11px;
  }}
  .hero h1 {{
    margin: 0 0 6px; font-size: 20px; font-weight: 700; color: var(--fg); letter-spacing: -0.01em;
  }}
  .hero h1 .prompt {{ color: var(--green); margin-right: 8px; }}
  .hero p {{
    margin: 0; font-size: 12.5px; color: var(--fg-2); max-width: 82ch;
  }}

  /* TUI Bordered Pane with notched title right on top border (ratatui / btop style) */
  .pane {{
    position: relative;
    background: var(--pane);
    border: 1px solid var(--border);
    padding: 16px 16px 14px;
    margin-bottom: 16px;
  }}
  .pane-title {{
    position: absolute; top: -9px; left: 12px;
    background: var(--bg); padding: 0 6px;
    font-size: 11.5px; font-weight: 700; color: var(--cyan); letter-spacing: 0.02em;
  }}
  .pane-meta {{
    position: absolute; top: -9px; right: 12px;
    background: var(--bg); padding: 0 6px;
    font-size: 11px; color: var(--dim);
  }}

  /* 3 Fixed Summary Panes */
  .summary-grid {{
    display: grid; grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px; margin-bottom: 20px;
  }}
  @media (max-width: 1020px) {{ .summary-grid {{ grid-template-columns: 1fr; }} }}
  .summary-pane {{
    position: relative; background: var(--pane); border: 1px solid var(--border);
    padding: 16px 14px 12px; display: flex; flex-direction: column; justify-content: space-between;
  }}
  .sum-big {{ font-size: 16px; font-weight: 700; margin: 2px 0 6px; color: var(--fg); }}
  .sum-big .vs {{ color: var(--dim); font-weight: 400; font-size: 13px; }}
  .sum-prose {{ font-size: 12px; color: var(--fg-2); margin: 0 0 12px; line-height: 1.5; }}

  /* Unicode block-bar gauge rows */
  .gauge-list {{ display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }}
  .gauge-row {{
    display: grid; grid-template-columns: 138px 1fr 78px 54px;
    align-items: center; gap: 6px; font-size: 12px; white-space: nowrap;
  }}
  .gauge-lbl {{ color: var(--fg); overflow: hidden; text-overflow: ellipsis; }}
  .gauge-bar {{ letter-spacing: -0.04em; font-size: 12px; }}
  .gauge-pct {{ text-align: right; font-weight: 700; }}
  .gauge-usd {{ text-align: right; color: var(--amber); }}

  /* Clickable jump tags tucked in bottom border footer */
  .pane-footer {{
    padding-top: 9px; border-top: 1px dashed var(--border);
    display: flex; align-items: center; flex-wrap: wrap; gap: 8px;
    font-size: 11.5px; color: var(--dim);
  }}
  .tui-jump {{
    background: transparent; border: 1px solid var(--border); color: var(--blue);
    font-family: var(--font); font-size: 11.5px; padding: 1px 7px; cursor: pointer;
    white-space: nowrap;
  }}
  .tui-jump:hover {{ border-color: var(--cyan); color: var(--cyan); background: var(--pane-hi); }}

  /* Deep Dive command filter bar */
  .cmd-bar {{
    background: #0e131b; border: 1px solid var(--border);
    padding: 8px 12px; margin-bottom: 16px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px;
  }}
  .cmd-left {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  .cmd-prompt {{ color: var(--green); font-weight: 700; }}
  .cmd-flag {{ color: var(--dim); font-size: 11.5px; }}
  .cmd-bar select {{
    background: var(--pane-hi); color: var(--cyan); border: 1px solid var(--border);
    font-family: var(--font); font-size: 12px; padding: 2px 6px; cursor: pointer;
  }}
  .cmd-bar select:hover {{ border-color: var(--cyan); }}
  .tui-check {{ display: inline-flex; align-items: center; gap: 5px; color: var(--dim); font-size: 11.5px; cursor: pointer; }}
  .tui-check input {{ accent-color: var(--cyan); }}

  /* 2-col Chart Grid */
  .charts-grid {{
    display: grid; grid-template-columns: 1.05fr 0.95fr; gap: 14px; margin-bottom: 16px;
  }}
  @media (max-width: 980px) {{ .charts-grid {{ grid-template-columns: 1fr; }} }}
  .charts-grid .pane {{ margin-bottom: 0; }}

  .track-hdr {{
    color: var(--amber); font-size: 11px; font-weight: 700; letter-spacing: 0.05em;
    margin: 8px 0 6px; text-transform: uppercase;
  }}
  .track-hdr:first-child {{ margin-top: 2px; }}
  .track-row {{
    display: grid; grid-template-columns: 192px 1fr 106px; align-items: center; gap: 10px;
    padding: 4px 0; border-bottom: 1px dotted #1f2836; font-size: 12px; white-space: nowrap;
  }}
  .track-row:last-child {{ border-bottom: none; }}

  /* Tables (htop / k9s density) */
  .table-wrap {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th {{
    text-align: left; color: var(--dim); font-weight: 700; font-size: 11px;
    text-transform: uppercase; letter-spacing: 0.05em;
    padding: 6px 8px; border-bottom: 1px solid var(--border); white-space: nowrap;
  }}
  td {{ padding: 6px 8px; border-bottom: 1px dotted #1c2432; white-space: nowrap; color: var(--fg-2); }}
  tr.row-item {{ cursor: pointer; }}
  tr.row-item:hover, tr.row-item.selected {{ background: #1a2433; }}
  tr.row-item.selected td:first-child {{ color: var(--cyan); font-weight: 700; }}

  .c-green {{ color: var(--green); }}
  .c-red {{ color: var(--red); }}
  .c-amber {{ color: var(--amber); }}
  .c-cyan {{ color: var(--cyan); }}
  .c-blue {{ color: var(--blue); }}
  .c-mag {{ color: var(--magenta); }}
  .c-dim {{ color: var(--dim); }}
  .c-fg {{ color: var(--fg); }}

  /* Milestone DAG inline */
  .dag {{ display: inline-flex; gap: 4px; align-items: center; }}
  .ms-ok {{ color: var(--green); font-weight: 700; }}
  .ms-fail {{ color: var(--red); font-weight: 700; }}
  .ms-dim {{ color: var(--dim); }}

  /* Head-to-head list rows */
  .h2h-line {{
    display: grid; grid-template-columns: 215px 118px 64px 96px 1fr 68px 72px;
    align-items: center; gap: 8px; padding: 5px 6px;
    border-bottom: 1px dotted #1c2432; cursor: pointer; font-size: 12px; white-space: nowrap;
  }}
  .h2h-line:hover {{ background: #1a2433; }}
  @media (max-width: 900px) {{
    .h2h-line {{ display: flex; flex-wrap: wrap; justify-content: space-between; }}
  }}

  .pack-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }}
  .pack-grid .pane {{ overflow-x: auto; }}
  @media (max-width: 960px) {{ .pack-grid {{ grid-template-columns: 1fr; }} }}

  .view-panel {{ display: none; }}
  .view-panel.active {{ display: block; }}

  /* Modal / Side Inspector (lazygit style) */
  .modal-bg {{
    position: fixed; inset: 0; background: rgba(5, 8, 12, 0.78);
    display: none; justify-content: flex-end; z-index: 60;
  }}
  .modal-bg.open {{ display: flex; }}
  .modal-pane {{
    width: min(760px, 96vw); height: 100%; overflow-y: auto;
    background: var(--bg); border-left: 2px solid var(--cyan);
    padding: 18px 20px 56px;
  }}
  .kv-box {{
    display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px;
    padding: 10px; background: var(--pane); border: 1px solid var(--border); margin: 12px 0 16px;
  }}
  .kv-box div span {{ display: block; color: var(--dim); font-size: 11px; }}
  .log-box {{ background: var(--pane); border: 1px solid var(--border); padding: 10px 12px; margin-bottom: 10px; }}
  .chk-line {{ display: flex; justify-content: space-between; gap: 10px; padding: 3px 0; border-top: 1px dotted #1f2836; font-size: 11.5px; }}

  /* Bottom vim/tmux keybinding bar */
  .tmux-bottom {{
    position: fixed; bottom: 0; left: 0; right: 0; z-index: 30;
    background: #141b24; border-top: 1px solid var(--border);
    padding: 0 16px; height: 28px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
    font-size: 11.5px; color: var(--dim); white-space: nowrap; overflow-x: auto;
  }}
  .vim-mode {{ background: var(--green); color: #0b0f14; font-weight: 800; padding: 1px 7px; margin-right: 8px; }}
  .k {{ color: var(--cyan); font-weight: 700; }}
  .empty {{ color: var(--dim); padding: 20px; text-align: center; }}
</style>
</head>
<body>
<div class="tmux-top">
  <div class="tmux-left">
    <span class="tmux-session">SWE-MILESTONE-AF</span>
    <div class="tmux-tabs">
      <button class="tui-tab active" data-tab="leaderboard" onclick="switchTab('leaderboard', this)">[1] overview</button>
      <button class="tui-tab" data-tab="packs" onclick="switchTab('packs', this)">[2] packs</button>
      <button class="tui-tab" data-tab="models" onclick="switchTab('models', this)">[3] models</button>
      <button class="tui-tab" data-tab="trials" onclick="switchTab('trials', this)">[4] audit</button>
    </div>
  </div>
  <div class="tmux-right">
    <span class="live-pill">● {mode_tag}</span>
    <span id="top-run-count"></span>
    {refresh_btn}
  </div>
</div>

<div class="term">
  <header class="hero">
    <h1><span class="prompt">$</span>Agent-first framework versus bare model</h1>
    <p>There&rsquo;s a lot of hype around the magic framework that makes agents write better code&mdash;and more importantly, evolve it over time. This benchmark is meant to prove that.</p>
  </header>

  <!-- FIXED TOP SUMMARY PANES (never change when deep-dive filters change) -->
  <section class="summary-grid" id="summary-grid"></section>

  <!-- DEEP DIVE COMMAND FILTER BAR -->
  <section id="deep-dive" class="cmd-bar">
    <div class="cmd-left">
      <span class="cmd-prompt">❯ filter</span>
      <span class="cmd-flag">--pack</span><select id="f-pack"></select>
      <span class="cmd-flag">--fw</span><select id="f-framework"></select>
      <span class="cmd-flag">--model</span><select id="f-model"></select>
      <span class="cmd-flag">--harness</span><select id="f-harness"></select>
      <span class="cmd-flag">--campaign</span><select id="f-campaign"></select>
      <button class="tui-keybtn" onclick="resetFilters()">[x] reset</button>
    </div>
    <div class="cmd-left">
      <label class="tui-check"><input type="checkbox" id="f-hide-infra" checked /> hide-infra-err</label>
      <label class="tui-check"><input type="checkbox" id="f-hide-fixture" checked /> real-llm-only</label>
      <span id="filter-status" class="c-cyan"></span>
    </div>
  </section>

  <!-- TAB 1: OVERVIEW -->
  <section id="tab-leaderboard" class="view-panel active">
    <div class="charts-grid">
      <div class="pane">
        <span class="pane-title">COST vs COMPLETION BY TRACK</span>
        <span class="pane-meta">apples-to-apples vs track bare baseline</span>
        <div id="chart-cost"></div>
      </div>
      <div class="pane">
        <span class="pane-title" id="chart-evo-title">MILESTONE RETENTION (M0 → M8)</span>
        <span class="pane-meta">stage survival %</span>
        <div id="chart-evo"></div>
      </div>
    </div>

    <div class="pane">
      <span class="pane-title">HEAD-TO-HEAD RUNS BY TRACK</span>
      <span class="pane-meta">click or Enter to inspect</span>
      <div id="chart-tracks"></div>
    </div>

    <div class="pane">
      <span class="pane-title">LEADERBOARD · STACK × MODEL × HARNESS</span>
      <span class="pane-meta" id="lb-meta"></span>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>STACK</th>
              <th>MODEL VERSION</th>
              <th>HARNESS</th>
              <th>STAGES</th>
              <th>SHIPPED</th>
              <th>$/SHIP</th>
              <th>AVG TIME</th>
              <th>Δ BARE</th>
            </tr>
          </thead>
          <tbody id="lb-body"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 2: PACKS -->
  <section id="tab-packs" class="view-panel">
    <div class="pack-grid" id="pack-grid"></div>
  </section>

  <!-- TAB 3: MODELS -->
  <section id="tab-models" class="view-panel">
    <div class="pane">
      <span class="pane-title">MODEL VERSION MATRIX</span>
      <span class="pane-meta">exact returned provider model IDs</span>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>PROVIDER / MODEL</th>
              <th>BARE (RAW)</th>
              <th>PI AGENT</th>
              <th>NO FRAMEWORK</th>
              <th>WITH FRAMEWORK</th>
              <th>TOTAL USD</th>
            </tr>
          </thead>
          <tbody id="models-body"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 4: AUDIT -->
  <section id="tab-trials" class="view-panel">
    <div class="pane">
      <span class="pane-title">ALL TRIALS · DETERMINISTIC AUDIT LOG</span>
      <span class="pane-meta">click row for full evidence</span>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>TRIAL ID</th>
              <th>PACK</th>
              <th>STACK</th>
              <th>MODEL</th>
              <th>HARNESS</th>
              <th>MILESTONES</th>
              <th>STATUS</th>
              <th>USD</th>
              <th>WALL</th>
            </tr>
          </thead>
          <tbody id="trials-body"></tbody>
        </table>
      </div>
    </div>
  </section>
</div>

<div class="modal-bg" id="drawer-bg" onclick="if(event.target===this) closeDrawer()">
  <div class="modal-pane" id="drawer"></div>
</div>

<div class="tmux-bottom">
  <div>
    <span class="vim-mode">TUI</span>
    <span class="k">1-4</span> tabs &nbsp;
    <span class="k">j/k</span> select row &nbsp;
    <span class="k">Enter</span> inspect &nbsp;
    <span class="k">x</span> reset filters &nbsp;
    <span class="k">r</span> refresh &nbsp;
    <span class="k">Esc</span> close drawer
  </div>
  <div class="c-dim">deterministic black-box graders · sqlite WAL</div>
</div>

<script>
let DATA = {embedded_json};
let SELECTED_IDX = 0;

const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}}[c]));
const fmtUsd = (v) => (v === null || v === undefined) ? "n/a" : (typeof v === "string" ? v : "$" + Number(v).toFixed(2));
const fmtUsd4 = (v) => (v === null || v === undefined) ? "n/a" : (typeof v === "string" ? v : "$" + Number(v).toFixed(4));
const fmtSec = (v) => (v === null || v === undefined) ? "-" : Number(v).toFixed(1) + "s";

function blockBar(pct, width = 12, colorClass = "c-green") {{
  const filled = Math.round((Math.max(0, Math.min(100, pct)) / 100) * width);
  const empty = width - filled;
  return `<span class="gauge-bar"><span class="${{colorClass}}">${{"█".repeat(filled)}}</span><span class="c-dim">${{"░".repeat(empty)}}</span></span>`;
}}

function switchTab(name, btn) {{
  document.querySelectorAll(".view-panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".tui-tab").forEach(b => b.classList.remove("active"));
  document.getElementById("tab-" + name).classList.add("active");
  if (btn) btn.classList.add("active");
  else {{
    const match = document.querySelector(`.tui-tab[data-tab="${{name}}"]`);
    if (match) match.classList.add("active");
  }}
}}

function isInfraError(t) {{
  if (t.status !== "failed" || !t.attempts || !t.attempts.length) return false;
  if (t.checkpoints && t.checkpoints.length > 0) return false;
  const a = t.attempts[0];
  return ["network_error","http_404","http_400","missing_credentials","pi_not_installed"].includes(a.stop_reason) ||
    (a.stop_reason === "no_artifact" && (a.wall_seconds || 0) < 3.0 && (a.output_tokens || 0) === 0);
}}

function displayModel(t) {{
  if (t.returned_models && t.returned_models.length) return t.returned_models[0];
  return t.requested_model_id;
}}
function shortModel(m) {{ return String(m || "").replace(/^claude-/, ""); }}
function displayHarness(t) {{
  if (t.harness_kind === "raw") return "bare";
  if (t.harness_kind === "pi") return "pi";
  if (t.harness_kind === "pi-autoresearch") return "pi-auto";
  return t.harness_config_id;
}}
function displayFramework(t) {{
  if (t.framework_key === "none") {{
    return t.framework_version.includes("rust") ? "Plain Rust" : (t.framework_version.includes("web") ? "Vanilla Web" : "No Framework");
  }}
  if (t.framework_key === "expo-exact") return "Expo Exact";
  if (t.framework_key === "truss") return "Truss 1.0";
  return t.framework_release_id;
}}
function milestoneScore(t) {{
  const total = (t.milestones || []).length || 1;
  return t.accepted_milestones / total;
}}
function isTerminalTrial(t) {{
  return t.status === "completed" || t.status === "failed" || t.status === "interrupted";
}}
function trialStatusBadge(t) {{
  if (t.shipped_final) return '<span class="c-green">✓ PASS</span>';
  if (t.status === "running") return '<span class="c-cyan">◌ RUN</span>';
  if (t.status === "planned") return '<span class="c-dim">· QUEUE</span>';
  return '<span class="c-red">✗ FAIL</span>';
}}
function allCleanRealTrials() {{
  return (DATA.trials || []).filter(t => t.status !== "skipped" && isTerminalTrial(t) && !isInfraError(t) && !t.is_fixture && !t.is_calibration);
}}
function allActiveRealTrials() {{
  return (DATA.trials || []).filter(t => t.status !== "skipped" && !isInfraError(t) && !t.is_fixture && !t.is_calibration);
}}

function jumpToPack(packId) {{
  resetFilters(false);
  document.getElementById("f-pack").value = packId;
  render();
  document.getElementById("deep-dive").scrollIntoView({{ behavior: "smooth", block: "start" }});
}}
function jumpToModel(modelId) {{
  resetFilters(false);
  document.getElementById("f-model").value = modelId;
  render();
  document.getElementById("deep-dive").scrollIntoView({{ behavior: "smooth", block: "start" }});
}}

function populateSelect(id, values) {{
  const el = document.getElementById(id);
  const cur = el.value;
  el.innerHTML = `<option value="">all</option>` + values.map(v => `<option value="${{esc(v)}}">${{esc(v)}}</option>`).join("");
  if (values.includes(cur)) el.value = cur;
}}

function initFilters() {{
  const ts = DATA.trials || [];
  populateSelect("f-pack", [...new Set(ts.map(t => t.pack_id))].sort());
  populateSelect("f-framework", [...new Set(ts.map(t => t.framework_key))].sort());
  populateSelect("f-model", [...new Set(ts.map(t => displayModel(t)))].sort());
  populateSelect("f-harness", [...new Set(ts.map(t => t.harness_kind))].sort());
  populateSelect("f-campaign", [...new Set(ts.map(t => t.campaign_id))].sort());
  ["f-pack","f-framework","f-model","f-harness","f-campaign","f-hide-infra","f-hide-fixture"].forEach(id => {{
    document.getElementById(id).onchange = render;
  }});
}}

function resetFilters(doRender = true) {{
  ["f-pack","f-framework","f-model","f-harness","f-campaign"].forEach(id => document.getElementById(id).value = "");
  document.getElementById("f-hide-infra").checked = true;
  document.getElementById("f-hide-fixture").checked = true;
  if (doRender) render();
}}

function filteredTrials() {{
  const fp = document.getElementById("f-pack").value;
  const ff = document.getElementById("f-framework").value;
  const fm = document.getElementById("f-model").value;
  const fh = document.getElementById("f-harness").value;
  const fc = document.getElementById("f-campaign").value;
  const hideInfra = document.getElementById("f-hide-infra").checked;
  const realOnly = document.getElementById("f-hide-fixture").checked;
  return (DATA.trials || []).filter(t => {{
    if (fp && t.pack_id !== fp) return false;
    if (ff && t.framework_key !== ff) return false;
    if (fm && displayModel(t) !== fm) return false;
    if (fh && t.harness_kind !== fh) return false;
    if (fc && t.campaign_id !== fc) return false;
    if (hideInfra && isInfraError(t)) return false;
    if (realOnly && (t.is_fixture || t.is_calibration)) return false;
    return true;
  }});
}}

function dagHtml(t) {{
  const msArr = t.milestones || [];
  const compact = msArr.length > 5;
  const sep = compact ? `<span class="c-dim"> </span>` : `<span class="c-dim">→</span>`;
  return `<span class="dag">` + msArr.map(ms => {{
    const st = (t.stage_outcomes[ms] || {{}}).status || "not_started";
    const lbl = compact ? ms.replace(/^M/, "") : ms;
    if (st === "accepted") return `<span class="ms-ok" title="${{ms}}: accepted">${{lbl}}✓</span>`;
    if (st === "running") return `<span class="c-cyan" title="${{ms}}: running">${{lbl}}◌</span>`;
    if (st === "failed" || st === "interrupted") return `<span class="ms-fail" title="${{ms}}: ${{st}}">${{lbl}}✗</span>`;
    return `<span class="ms-dim" title="${{ms}}: ${{st}}">${{lbl}}·</span>`;
  }}).join(sep) + `</span>`;
}}

function renderSummary() {{
  // Permanently anchored to full clean completed dataset — independent of filters below
  const exec = allCleanRealTrials();
  const allReal = allActiveRealTrials();
  const runningCnt = allReal.filter(t => t.status === "running").length;
  const queuedCnt = allReal.filter(t => t.status === "planned").length;
  const liveSuffix = (runningCnt || queuedCnt)
    ? ` · ${{runningCnt}} run${{queuedCnt ? ` · ${{queuedCnt}} queued` : ""}}`
    : "";
  document.getElementById("top-run-count").textContent = `${{exec.length}} done${{liveSuffix}}`;

  const sysPacks = ["truss-sort", "ripgrep-glob", "ripgrep-glob-m8"];
  const webPacks = ["room-list-web", "navidrome-library-web", "navidrome-library-web-m8"];

  const statsOf = (arr) => {{
    const n = arr.length;
    const shipped = arr.filter(t => t.shipped_final).length;
    const pct = n ? Math.round((100 * shipped) / n) : 0;
    const msPct = n ? Math.round((100 * arr.reduce((a, b) => a + milestoneScore(b), 0)) / n) : 0;
    const avgUsd = n ? arr.reduce((a, b) => a + (b.total_usd || 0), 0) / n : 0;
    return {{ n, shipped, pct, msPct, avgUsd }};
  }};

  const gRow = (label, st, colorCls) => `
    <div class="gauge-row">
      <span class="gauge-lbl">${{esc(label)}}</span>
      ${{blockBar(st.pct, 10, colorCls)}}
      <span class="gauge-pct ${{st.pct===100?'c-green':(st.pct>=75?'c-fg':'c-amber')}}">${{st.pct}}% (${{st.shipped}}/${{st.n}})</span>
      <span class="gauge-usd">$${{st.avgUsd.toFixed(2)}}</span>
    </div>`;

  const sys = exec.filter(t => sysPacks.includes(t.pack_id));
  const trussSys = statsOf(sys.filter(t => t.framework_key === "truss"));
  const rustPi = statsOf(sys.filter(t => t.framework_key === "none" && t.harness_kind === "pi"));
  const rustBare = statsOf(sys.filter(t => t.framework_key === "none" && t.harness_kind === "raw"));
  const trussMult = rustBare.avgUsd > 0 ? (trussSys.avgUsd / rustBare.avgUsd).toFixed(1) : "—";
  const presentSys = sysPacks.filter(p => allReal.some(t => t.pack_id === p));

  const web = exec.filter(t => webPacks.includes(t.pack_id));
  const exactWeb = statsOf(web.filter(t => t.framework_key === "expo-exact"));
  const vanPi = statsOf(web.filter(t => t.framework_key === "none" && t.harness_kind === "pi"));
  const vanBare = statsOf(web.filter(t => t.framework_key === "none" && t.harness_kind === "raw"));
  const exactMult = vanBare.avgUsd > 0 ? (exactWeb.avgUsd / vanBare.avgUsd).toFixed(1) : "—";
  const presentWeb = webPacks.filter(p => allReal.some(t => t.pack_id === p));

  const byModel = new Map();
  for (const t of exec) {{
    const m = displayModel(t);
    if (!byModel.has(m)) byModel.set(m, []);
    byModel.get(m).push(t);
  }}
  const modelList = [...byModel.entries()].map(([m, arr]) => ({{ id: m, ...statsOf(arr) }}))
    .sort((a, b) => b.pct - a.pct || a.avgUsd - b.avgUsd);
  const piNone = statsOf(exec.filter(t => t.framework_key === "none" && t.harness_kind === "pi"));
  const bareNone = statsOf(exec.filter(t => t.framework_key === "none" && t.harness_kind === "raw"));

  document.getElementById("summary-grid").innerHTML = `
    <div class="summary-pane">
      <span class="pane-title">1 · TRUSS 1.0 vs PLAIN RUST</span>
      <div>
        <div class="sum-big"><span class="c-green">${{trussSys.pct}}% shipped</span> <span class="vs">vs ${{rustPi.pct}}% plain Rust</span></div>
        <p class="sum-prose">Truss passed ${{trussSys.msPct}}% of stages with formal proof replay (${{trussSys.shipped}}/${{trussSys.n}} full runs) vs ${{rustPi.msPct}}% for plain Rust · pi, at ~${{trussMult}}x bare cost.</p>
        <div class="gauge-list">
          ${{gRow("Truss 1.0 · pi", trussSys, "c-green")}}
          ${{gRow("Plain Rust · pi", rustPi, "c-cyan")}}
          ${{gRow("Plain Rust · bare", rustBare, "c-blue")}}
        </div>
      </div>
      <div class="pane-footer">
        ${{presentSys.map(p => `<button class="tui-jump" onclick="jumpToPack('${{esc(p)}}')">[${{esc(p)}} →]</button>`).join("")}}
      </div>
    </div>

    <div class="summary-pane">
      <span class="pane-title">2 · EXPO EXACT vs VANILLA WEB</span>
      <div>
        <div class="sum-big"><span class="c-amber">${{exactWeb.pct}}% shipped</span> <span class="vs">vs ${{vanPi.pct}}% vanilla web</span></div>
        <p class="sum-prose">Exact passed ${{exactWeb.msPct}}% of Playwright Chromium stages (${{exactWeb.shipped}}/${{exactWeb.n}} full runs) vs ${{vanPi.msPct}}% for vanilla web · pi, at ~${{exactMult}}x bare cost.</p>
        <div class="gauge-list">
          ${{gRow("Vanilla Web · pi", vanPi, "c-green")}}
          ${{gRow("Vanilla Web · bare", vanBare, "c-blue")}}
          ${{gRow("Expo Exact · pi", exactWeb, "c-amber")}}
        </div>
      </div>
      <div class="pane-footer">
        ${{presentWeb.map(p => `<button class="tui-jump" onclick="jumpToPack('${{esc(p)}}')">[${{esc(p)}} →]</button>`).join("")}}
      </div>
    </div>

    <div class="summary-pane">
      <span class="pane-title">3 · FRAMEWORKS vs BASE MODELS</span>
      <div>
        <div class="sum-big"><span class="c-cyan">PI REQUIRED</span> <span class="vs">for pre-1.0 DSLs</span></div>
        <p class="sum-prose">Bare prompts ship ${{bareNone.pct}}% on standard stacks (${{bareNone.msPct}}% of stages) but fail cold on new DSLs. Click a model below to compare.</p>
        <div class="gauge-list">
          ${{modelList.map((m, i) => gRow(shortModel(m.id), m, i === 0 ? "c-cyan" : "c-mag")).join("")}}
          ${{gRow("Plain · pi", piNone, "c-green")}}
          ${{gRow("Plain · bare", bareNone, "c-blue")}}
        </div>
      </div>
      <div class="pane-footer">
        ${{modelList.map(m => `<button class="tui-jump" onclick="jumpToModel('${{esc(m.id)}}')">[${{esc(shortModel(m.id))}} →]</button>`).join("")}}
      </div>
    </div>
  `;
}}

function renderCharts(trials) {{
  const execAll = trials.filter(t => t.status !== "skipped");
  const exec = execAll.filter(isTerminalTrial);
  const costEl = document.getElementById("chart-cost");
  const evoEl = document.getElementById("chart-evo");
  const trackEl = document.getElementById("chart-tracks");
  if (!execAll.length) {{
    costEl.innerHTML = evoEl.innerHTML = trackEl.innerHTML = '<div class="empty">-- no matching rows --</div>';
    return;
  }}

  const webPacks = ["room-list-web", "navidrome-library-web", "navidrome-library-web-m8"];
  const sysPacks = ["truss-sort", "ripgrep-glob", "ripgrep-glob-m8", "room-list-micro"];

  const renderTrackCost = (title, packList, defs) => {{
    const scoped = exec.filter(t => packList.includes(t.pack_id));
    if (!scoped.length) return "";
    const bareArr = scoped.filter(t => t.framework_key === "none" && t.harness_kind === "raw");
    const bareAvg = bareArr.length ? bareArr.reduce((a, b) => a + (b.total_usd || 0), 0) / bareArr.length : 0;
    const rows = defs.map(s => {{
      const arr = scoped.filter(s.pred);
      if (!arr.length) return "";
      const msPct = Math.round(100 * arr.reduce((a, b) => a + milestoneScore(b), 0) / arr.length);
      const shipped = arr.filter(t => t.shipped_final).length;
      const avgUsd = arr.reduce((a, b) => a + (b.total_usd || 0), 0) / arr.length;
      const mult = s.isBare ? "1.0x" : (bareAvg > 0 ? `${{(avgUsd / bareAvg).toFixed(1)}}x` : "");
      return `
        <div class="track-row">
          <span class="c-fg">${{s.name}} <span class="c-dim">(${{shipped}}/${{arr.length}})</span></span>
          <span>${{blockBar(msPct, 14, s.cls)}} <span class="${{s.cls}}">${{String(msPct).padStart(3, " ")}}%</span></span>
          <span style="text-align:right"><span class="c-amber">$${{avgUsd.toFixed(2)}}</span> <span class="c-dim">${{mult}}</span></span>
        </div>`;
    }}).join("");
    return rows ? `<div class="track-hdr">── ${{title}}</div>${{rows}}` : "";
  }};

  costEl.innerHTML =
    (renderTrackCost("SYSTEMS TRACK (vs plain Rust bare)", sysPacks, [
      {{ name: "Truss 1.0 · pi", cls: "c-mag", pred: t => t.framework_key === "truss" && t.harness_kind === "pi" }},
      {{ name: "Plain Rust · pi", cls: "c-green", pred: t => t.framework_key === "none" && t.harness_kind === "pi" }},
      {{ name: "Plain Rust · bare", cls: "c-blue", isBare: true, pred: t => t.framework_key === "none" && t.harness_kind === "raw" }},
    ]) +
    renderTrackCost("WEB UI TRACK (vs vanilla web bare)", webPacks, [
      {{ name: "Vanilla Web · pi", cls: "c-green", pred: t => t.framework_key === "none" && t.harness_kind === "pi" }},
      {{ name: "Vanilla Web · bare", cls: "c-blue", isBare: true, pred: t => t.framework_key === "none" && t.harness_kind === "raw" }},
      {{ name: "Expo Exact · pi", cls: "c-amber", pred: t => t.framework_key === "expo-exact" && t.harness_kind === "pi" }},
    ])) || '<div class="empty">-- waiting for completed trials --</div>';

  // Dynamic milestone survival chart (scales cleanly from M0..M3 up to M0..M8+)
  const stacks = [
    {{ name: "Truss 1.0 · pi", color: "#d2a8ff", pred: t => t.framework_key === "truss" && t.harness_kind === "pi" }},
    {{ name: "Expo Exact · pi", color: "#e3b341", pred: t => t.framework_key === "expo-exact" && t.harness_kind === "pi" }},
    {{ name: "Plain · pi", color: "#3fb950", pred: t => t.framework_key === "none" && t.harness_kind === "pi" }},
    {{ name: "Plain · bare", color: "#79c0ff", pred: t => t.framework_key === "none" && t.harness_kind === "raw" }},
  ];
  const msSet = new Set();
  (exec.length ? exec : execAll).forEach(t => (t.milestones || []).forEach(m => msSet.add(m)));
  const msList = [...msSet].sort((a, b) => (parseInt(a.slice(1), 10) || 0) - (parseInt(b.slice(1), 10) || 0));
  const evoTitleEl = document.getElementById("chart-evo-title");
  if (evoTitleEl && msList.length) {{
    evoTitleEl.textContent = `MILESTONE RETENTION (${{msList[0]}} → ${{msList[msList.length - 1]}})`;
  }}
  const activeStacks = stacks.filter(s => exec.some(s.pred));
  if (!activeStacks.length || !msList.length) {{
    evoEl.innerHTML = '<div class="empty">-- waiting for completed trials --</div>';
  }} else {{
    const dense = msList.length > 5;
    const W = dense ? 620 : 540, H = 196, padL = 36, padR = 12, padT = 22, padB = 26;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const yFor = (p) => padT + (1 - p) * plotH;
    let svg = `<svg width="100%" viewBox="0 0 ${{W}} ${{H}}" xmlns="http://www.w3.org/2000/svg">`;
    [0, 0.25, 0.5, 0.75, 1].forEach(p => {{
      if (!dense && (p === 0.25 || p === 0.75)) return;
      const y = yFor(p);
      svg += `<line x1="${{padL}}" y1="${{y}}" x2="${{W-padR}}" y2="${{y}}" stroke="#232d3b" stroke-dasharray="${{p===0?'':'2,3'}}"/>`;
      svg += `<text x="${{padL-6}}" y="${{y+3}}" fill="#6e7681" font-family="monospace" font-size="9.5" text-anchor="end">${{Math.round(p*100)}}%</text>`;
    }});
    const groupW = plotW / msList.length;
    const groupGap = dense ? 10 : 22;
    const bw = Math.min(28, (groupW - groupGap) / Math.max(1, activeStacks.length));
    const showBarLbl = !dense && bw >= 16;
    msList.forEach((m, mi) => {{
      const gx = padL + mi * groupW + (groupW - bw * activeStacks.length) / 2;
      svg += `<text x="${{padL + mi * groupW + groupW / 2}}" y="${{H-7}}" fill="#56d4dd" font-family="monospace" font-size="11" font-weight="700" text-anchor="middle">${{m}}</text>`;
      activeStacks.forEach((s, si) => {{
        const arr = exec.filter(s.pred).filter(t => (t.milestones || []).includes(m));
        if (!arr.length) return;
        const pct = arr.filter(t => t.stage_outcomes[m] && t.stage_outcomes[m].status === "accepted").length / arr.length;
        const pctInt = Math.round(pct * 100);
        const bh = Math.max(2, pct * plotH);
        const x = gx + si * bw;
        const y = padT + plotH - bh;
        const barW = Math.max(dense ? 6 : 10, bw - (dense ? 2.5 : 5));
        svg += `<rect x="${{x}}" y="${{y}}" width="${{barW}}" height="${{bh}}" fill="${{s.color}}" fill-opacity="0.9"><title>${{s.name}} ${{m}}: ${{pctInt}}% (${{arr.filter(t => t.stage_outcomes[m] && t.stage_outcomes[m].status === "accepted").length}}/${{arr.length}})</title></rect>`;
        if (showBarLbl) {{
          svg += `<text x="${{x + barW/2}}" y="${{y - 5}}" fill="#b1bac4" font-family="monospace" font-size="8.5" text-anchor="middle">${{pctInt}}%</text>`;
        }}
      }});
    }});
    svg += `</svg><div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:6px;font-size:11.5px;color:var(--fg-2)">` +
      activeStacks.map(s => {{
        const firstM = msList[0], lastM = msList[msList.length - 1];
        const aLast = exec.filter(s.pred).filter(t => (t.milestones || []).includes(lastM));
        const tailStr = dense && aLast.length
          ? ` <span class="c-dim">(${{lastM}}: ${{Math.round(100 * aLast.filter(t => t.stage_outcomes[lastM] && t.stage_outcomes[lastM].status === "accepted").length / aLast.length)}}%)</span>`
          : "";
        return `<span><span style="color:${{s.color}}">■</span> ${{s.name}}${{tailStr}}</span>`;
      }}).join("") + `</div>`;
    evoEl.innerHTML = svg;
  }}

  // Head-to-head list by track (includes live running & queued overnight runs!)
  const renderTrack = (title, packList) => {{
    const rows = execAll.filter(t => packList.includes(t.pack_id));
    if (!rows.length) return "";
    rows.sort((a, b) => a.pack_id.localeCompare(b.pack_id) || displayModel(a).localeCompare(displayModel(b)) || a.framework_key.localeCompare(b.framework_key));
    return `<div class="track-hdr">── ${{title}}</div>` + rows.map(t => `
      <div class="h2h-line" onclick="openTrial('${{esc(t.trial_id)}}')">
        <span class="c-dim">${{esc(t.pack_id)}}</span>
        <span class="c-fg" style="font-weight:700">${{esc(displayFramework(t))}}</span>
        <span class="c-cyan">[${{esc(displayHarness(t))}}]</span>
        <span class="c-blue">${{esc(shortModel(displayModel(t)))}}</span>
        <span>${{dagHtml(t)}}</span>
        <span class="c-amber" style="text-align:right">${{fmtUsd(t.total_usd)}}</span>
        <span style="text-align:right">${{trialStatusBadge(t)}}</span>
      </div>`).join("");
  }};
  trackEl.innerHTML =
    renderTrack("SYSTEMS & PROOF TRACK (truss check + native binary)", sysPacks) +
    renderTrack("WEB UI TRACK (Playwright Chromium)", webPacks);
}}

function renderLeaderboard(trials) {{
  const exec = trials.filter(t => t.status !== "skipped" && isTerminalTrial(t));
  const bareRate = exec.filter(t => t.framework_key === "none" && t.harness_kind === "raw");
  const baseShipPct = bareRate.length ? (bareRate.filter(t => t.shipped_final).length / bareRate.length) : 0;

  const groups = new Map();
  for (const t of exec) {{
    const key = [displayFramework(t), t.provider, displayModel(t), t.harness_kind].join("|");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(t);
  }}
  const rows = [];
  for (const grp of groups.values()) {{
    const shipped = grp.filter(t => t.shipped_final).length;
    const shipRate = shipped / grp.length;
    const avgMs = grp.reduce((a, b) => a + milestoneScore(b), 0) / grp.length;
    const totalUsd = grp.reduce((a, b) => a + (b.total_usd || 0), 0);
    const avgWall = grp.reduce((a, b) => a + (b.total_wall_seconds || 0), 0) / grp.length;
    rows.push({{
      key: grp[0].framework_key,
      fwLabel: displayFramework(grp[0]),
      model: displayModel(grp[0]),
      harness: displayHarness(grp[0]),
      harnessKind: grp[0].harness_kind,
      n: grp.length,
      shipped,
      shipRate,
      avgMs,
      costPerShipped: shipped > 0 ? totalUsd / shipped : "unreached",
      avgWall,
      deltaPct: Math.round((shipRate - baseShipPct) * 100),
      trials: grp
    }});
  }}
  rows.sort((a, b) => b.shipRate - a.shipRate || b.avgMs - a.avgMs || (typeof a.costPerShipped === "number" ? a.costPerShipped : 999) - (typeof b.costPerShipped === "number" ? b.costPerShipped : 999));

  document.getElementById("lb-meta").textContent = `${{rows.length}} configs`;
  const tbody = document.getElementById("lb-body");
  if (!rows.length) {{
    tbody.innerHTML = '<tr><td colspan="9" class="empty">-- no matching rows --</td></tr>';
    return;
  }}
  window._LB_ROWS = rows;
  if (SELECTED_IDX >= rows.length) SELECTED_IDX = 0;

  tbody.innerHTML = rows.map((r, i) => {{
    const pct = Math.round(r.shipRate * 100);
    const msPct = Math.round(r.avgMs * 100);
    const deltaHtml = r.key === "none" && r.harnessKind === "raw"
      ? '<span class="c-dim">base</span>'
      : (r.deltaPct > 0 ? `<span class="c-green">+${{r.deltaPct}}%</span>` : (r.deltaPct < 0 ? `<span class="c-red">${{r.deltaPct}}%</span>` : '<span class="c-dim">0%</span>'));
    const barCls = pct === 100 ? "c-green" : (pct > 0 ? "c-amber" : "c-red");
    return `
      <tr class="row-item ${{i===SELECTED_IDX?'selected':''}}" data-idx="${{i}}" onclick="SELECTED_IDX=${{i}}; openGroupDrawer(${{i}})">
        <td>${{i===SELECTED_IDX?'▸':' '}} ${{String(i+1).padStart(2,'0')}}</td>
        <td class="c-fg" style="font-weight:700">${{esc(r.fwLabel)}}</td>
        <td class="c-blue">${{esc(shortModel(r.model))}}</td>
        <td class="c-cyan">[${{esc(r.harness)}}]</td>
        <td>${{blockBar(msPct, 8, barCls)}} ${{msPct}}%</td>
        <td class="${{barCls}}" style="font-weight:700">${{pct}}% (${{r.shipped}}/${{r.n}})</td>
        <td class="c-amber">${{fmtUsd(r.costPerShipped)}}</td>
        <td class="c-dim">${{fmtSec(r.avgWall)}}</td>
        <td>${{deltaHtml}}</td>
      </tr>`;
  }}).join("");
}}

function renderPacks(trials) {{
  const byPack = new Map();
  for (const t of trials) {{
    if (!byPack.has(t.pack_id)) byPack.set(t.pack_id, []);
    byPack.get(t.pack_id).push(t);
  }}
  const el = document.getElementById("pack-grid");
  if (!byPack.size) {{ el.innerHTML = '<div class="empty">-- no matching packs --</div>'; return; }}
  el.innerHTML = [...byPack.entries()].map(([packId, arr]) => `
    <div class="pane" style="margin-bottom:0">
      <span class="pane-title">${{esc(packId)}}</span>
      <span class="pane-meta">${{arr.length}} runs</span>
      ${{arr.map(t => `
        <div class="track-row" style="grid-template-columns:120px 62px 86px 1fr 62px;cursor:pointer" onclick="openTrial('${{esc(t.trial_id)}}')">
          <span class="c-fg" style="font-weight:700">${{esc(displayFramework(t))}}</span>
          <span class="c-cyan">[${{esc(displayHarness(t))}}]</span>
          <span class="c-blue">${{esc(shortModel(displayModel(t)))}}</span>
          <span>${{dagHtml(t)}}</span>
          <span class="c-amber" style="text-align:right">${{fmtUsd(t.total_usd)}}</span>
        </div>`).join("")}}
    </div>`).join("");
}}

function renderModels(trials) {{
  const byM = new Map();
  for (const t of trials.filter(x => x.status !== "skipped" && isTerminalTrial(x))) {{
    const k = t.provider + "|" + displayModel(t);
    if (!byM.has(k)) byM.set(k, []);
    byM.get(k).push(t);
  }}
  const cell = (arr) => arr.length ? `${{arr.filter(x => x.shipped_final).length}}/${{arr.length}} (${{Math.round(100 * arr.filter(x => x.shipped_final).length / arr.length)}}%)` : "—";
  const tb = document.getElementById("models-body");
  if (!byM.size) {{ tb.innerHTML = '<tr><td colspan="6" class="empty">-- no matching models --</td></tr>'; return; }}
  tb.innerHTML = [...byM.entries()].map(([k, arr]) => {{
    const [prov, mod] = k.split("|");
    const totalUsd = arr.reduce((a, b) => a + (b.total_usd || 0), 0);
    return `
      <tr>
        <td class="c-blue" style="font-weight:700">${{esc(prov)}} / ${{esc(mod)}}</td>
        <td>${{cell(arr.filter(x => x.harness_kind === "raw"))}}</td>
        <td>${{cell(arr.filter(x => x.harness_kind === "pi"))}}</td>
        <td>${{cell(arr.filter(x => x.framework_key === "none"))}}</td>
        <td>${{cell(arr.filter(x => x.framework_key !== "none"))}}</td>
        <td class="c-amber">${{fmtUsd(totalUsd)}}</td>
      </tr>`;
  }}).join("");
}}

function renderTrials(trials) {{
  const tb = document.getElementById("trials-body");
  if (!trials.length) {{ tb.innerHTML = '<tr><td colspan="9" class="empty">-- no matching trials --</td></tr>'; return; }}
  tb.innerHTML = trials.map(t => `
    <tr class="row-item" onclick="openTrial('${{esc(t.trial_id)}}')">
      <td class="c-dim">${{esc(t.trial_id)}}</td>
      <td class="c-fg">${{esc(t.pack_id)}}</td>
      <td class="c-fg" style="font-weight:700">${{esc(displayFramework(t))}}</td>
      <td class="c-blue">${{esc(shortModel(displayModel(t)))}}</td>
      <td class="c-cyan">[${{esc(displayHarness(t))}}]</td>
      <td>${{dagHtml(t)}}</td>
      <td>${{trialStatusBadge(t)}}</td>
      <td class="c-amber">${{fmtUsd4(t.total_usd)}}</td>
      <td class="c-dim">${{fmtSec(t.total_wall_seconds)}}</td>
    </tr>`).join("");
}}

function openGroupDrawer(idx) {{
  const r = window._LB_ROWS && window._LB_ROWS[idx];
  if (!r) return;
  if (r.trials.length === 1) return openTrial(r.trials[0].trial_id);
  const el = document.getElementById("drawer");
  el.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px">
      <div>
        <div class="c-cyan" style="font-weight:700;font-size:15px">${{esc(r.fwLabel)}} · ${{esc(shortModel(r.model))}} [${{esc(r.harness)}}]</div>
        <div class="c-dim">${{r.shipped}}/${{r.n}} shipped · select a run to inspect</div>
      </div>
      <button class="tui-keybtn" onclick="closeDrawer()">[Esc] close</button>
    </div>
    ${{r.trials.map(t => `
      <div class="h2h-line" style="grid-template-columns:195px 1fr 70px 70px" onclick="openTrial('${{esc(t.trial_id)}}')">
        <span class="c-fg" style="font-weight:700">${{esc(t.pack_id)}}</span>
        <span>${{dagHtml(t)}}</span>
        <span class="c-amber" style="text-align:right">${{fmtUsd(t.total_usd)}}</span>
        <span style="text-align:right">${{trialStatusBadge(t)}}</span>
      </div>`).join("")}}`;
  document.getElementById("drawer-bg").classList.add("open");
}}

function openTrial(trialId) {{
  const t = (DATA.trials || []).find(x => x.trial_id === trialId);
  if (!t) return;
  const el = document.getElementById("drawer");
  el.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:10px">
      <div>
        <div class="c-cyan" style="font-weight:700;font-size:15px">${{esc(displayFramework(t))}} :: ${{esc(t.pack_id)}}</div>
        <div class="c-dim">${{esc(t.trial_id)}} · ${{esc(t.campaign_id)}}</div>
      </div>
      <button class="tui-keybtn" onclick="closeDrawer()">[Esc] close</button>
    </div>
    <div class="kv-box">
      <div><span>PROVIDER / MODEL</span><strong class="c-blue">${{esc(t.provider)}} / ${{esc(displayModel(t))}}</strong></div>
      <div><span>HARNESS</span><strong class="c-cyan">[${{esc(displayHarness(t))}}]</strong> <span style="display:inline" class="c-dim">${{esc(t.harness_config_id)}}</span></div>
      <div><span>SPEND / WALL</span><strong class="c-amber">${{fmtUsd4(t.total_usd)}}</strong> · ${{fmtSec(t.total_wall_seconds)}}</div>
      <div><span>STACK DIGEST</span><span style="color:var(--fg-2);word-break:break-all">${{esc(t.framework_digest)}}</span></div>
    </div>
    <div class="track-hdr">── ATTEMPTS (${{t.attempts.length}})</div>
    ${{t.attempts.map(a => `
      <div class="log-box">
        <div style="display:flex;justify-content:space-between">
          <strong class="c-fg">${{esc(a.milestone_id)}} · attempt #${{a.attempt_index}}</strong>
          <span class="${{a.status==='submitted'?'c-green':'c-red'}}">${{esc(a.status)}} (${{esc(a.stop_reason)}})</span>
        </div>
        <div class="c-dim" style="margin-top:4px;font-size:11.5px">
          turns=${{a.public_iterations}} · in=${{a.input_tokens ?? "?"}} out=${{a.output_tokens ?? "?"}} · usd=<span class="c-amber">${{fmtUsd4(a.derived_usd)}}</span> · wall=${{fmtSec(a.wall_seconds)}}
          ${{a.request_id ? `<br>req_id=${{esc(a.request_id)}}` : ''}}
          ${{a.infra_error ? `<br><span class="c-red">err=${{esc(a.infra_error)}}</span>` : ''}}
        </div>
      </div>`).join("") || '<div class="empty">-- no attempts --</div>'}}
    <div class="track-hdr">── CHECKPOINTS &amp; DETERMINISTIC VERDICTS (${{t.checkpoints.length}})</div>
    ${{t.checkpoints.map(cp => `
      <div class="log-box">
        <div><strong class="c-fg">${{esc(cp.milestone_id)}}</strong> <span class="c-dim">${{esc(cp.checkpoint_id)}} · sha256:${{esc(cp.source_artifact_digest.slice(0,16))}}…</span></div>
        ${{cp.verdicts.map(v => `
          <div style="margin-top:6px">
            <div style="display:flex;justify-content:space-between;margin-bottom:4px">
              <span class="c-dim">${{esc(v.evaluator_revision)}}</span>
              <span class="${{v.passed?'c-green':'c-red'}}" style="font-weight:700">${{v.passed?'✓ ACCEPTED':'✗ FAILED'}} (${{v.mandatory_passed}}/${{v.mandatory_total}})</span>
            </div>
            ${{v.requirements.map(r => `
              <div class="chk-line">
                <span class="c-fg-2">${{esc(r.id)}}</span>
                <span class="${{r.passed?'c-green':'c-red'}}">${{r.passed?'PASS':'FAIL'}} · ${{esc(r.detail)}}</span>
              </div>`).join("")}}
          </div>`).join("")}}
      </div>`).join("") || '<div class="empty">-- no checkpoints --</div>'}}`;
  document.getElementById("drawer-bg").classList.add("open");
}}

function closeDrawer() {{ document.getElementById("drawer-bg").classList.remove("open"); }}

function render() {{
  const totalClean = allActiveRealTrials().length;
  const trials = filteredTrials();
  renderSummary();
  const st = document.getElementById("filter-status");
  if (st) st.textContent = trials.length === totalClean ? `${{trials.length}}/${{totalClean}} runs` : `filtered: ${{trials.length}}/${{totalClean}}`;
  renderCharts(trials);
  renderLeaderboard(trials);
  renderPacks(trials);
  renderModels(trials);
  renderTrials(trials);
}}

async function refreshLive() {{
  const res = await fetch("/api/report.json");
  DATA = await res.json();
  initFilters();
  render();
}}

// Real TUI keyboard shortcuts
document.addEventListener("keydown", (e) => {{
  if (e.target && ["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
  if (e.key === "Escape") {{ closeDrawer(); return; }}
  if (e.key === "1") {{ switchTab("leaderboard"); return; }}
  if (e.key === "2") {{ switchTab("packs"); return; }}
  if (e.key === "3") {{ switchTab("models"); return; }}
  if (e.key === "4") {{ switchTab("trials"); return; }}
  if (e.key === "r") {{ refreshLive(); return; }}
  if (e.key === "x") {{ resetFilters(); return; }}
  if (e.key === "j" && window._LB_ROWS && window._LB_ROWS.length) {{
    SELECTED_IDX = Math.min(window._LB_ROWS.length - 1, SELECTED_IDX + 1);
    renderLeaderboard(filteredTrials());
    return;
  }}
  if (e.key === "k" && window._LB_ROWS && window._LB_ROWS.length) {{
    SELECTED_IDX = Math.max(0, SELECTED_IDX - 1);
    renderLeaderboard(filteredTrials());
    return;
  }}
  if (e.key === "Enter" && window._LB_ROWS && window._LB_ROWS[SELECTED_IDX]) {{
    openGroupDrawer(SELECTED_IDX);
  }}
}});

initFilters();
render();
</script>
</body>
</html>
"""


def write_html_report(ledger: Ledger, out_path: Path, campaign_id: str | None = None) -> Path:
    data = build_report_data(ledger, campaign_id=campaign_id, include_fixtures=True, include_calibration=True)
    out_path = out_path.expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_viewer_html(data, live_mode=False), encoding="utf-8")
    return out_path


def serve_viewer(ledger: Ledger, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """Serve the live SQLite-backed Results Viewer locally with zero external dependencies."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            if self.path.startswith("/api/report.json"):
                payload = json.dumps(
                    build_report_data(ledger, include_fixtures=True, include_calibration=True)
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            html = render_viewer_html(
                build_report_data(ledger, include_fixtures=True, include_calibration=True), live_mode=True
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}/"
    print(f"SWE-Milestone-AF Results Viewer listening on {url} (Ctrl+C to stop)")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
