#!/usr/bin/env bun
/**
 * Independent Playwright Chromium grader for Navidrome Multi-Library Web pack
 * (grounded in navidrome/navidrome v0.57.0 -> v0.58.0, milestone_003_sub-01..04).
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const exactNodeModules = path.resolve(import.meta.dir, '../../../.vendor/exact/node_modules');
const { chromium } = require(path.join(exactNodeModules, 'playwright-core'));

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.wasm': 'application/wasm',
};

function startStaticServer(initialDir) {
  let activeDir = initialDir;
  const server = http.createServer((req, res) => {
    const urlPath = (req.url || '/').split('?')[0];
    let rel = urlPath === '/' ? 'index.html' : urlPath.replace(/^\/+/, '');
    let filePath = path.join(activeDir, rel);
    if (!fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
      filePath = path.join(activeDir, 'index.html');
    }
    if (!fs.existsSync(filePath)) {
      res.writeHead(404);
      res.end('Not found');
      return;
    }
    res.writeHead(200, { 'Content-Type': MIME[path.extname(filePath)] || 'application/octet-stream' });
    fs.createReadStream(filePath).pipe(res);
  });
  return new Promise((resolve) => {
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({
        url: `http://127.0.0.1:${addr.port}/`,
        setDir: (d) => { activeDir = d; },
        close: () => new Promise((r) => server.close(r)),
      });
    });
  });
}

async function sendAction(page, payload) {
  const input = page.locator('[aria-label="Event JSON"], [data-testid="event-input"], input[type="text"], textarea').first();
  const btn = page.getByRole('button', { name: /Send Event/i }).first();
  await input.fill(JSON.stringify(payload));
  await btn.click();
  await page.waitForTimeout(80);
}

async function visibleTrackIds(page) {
  return await page.evaluate(() => {
    const tagged = Array.from(document.querySelectorAll('[data-track-id]')).filter((el) => {
      const s = getComputedStyle(el);
      return s.display !== 'none' && s.visibility !== 'hidden';
    });
    if (tagged.length > 0) return tagged.map((el) => el.getAttribute('data-track-id'));
    const items = Array.from(document.querySelectorAll('[role="listitem"], li')).filter((el) => {
      const s = getComputedStyle(el);
      return s.display !== 'none' && s.visibility !== 'hidden';
    });
    return items.map((el) => {
      const m = (el.textContent || '').match(/\b(trk_[a-z0-9_]+)\b/);
      return m ? m[1] : (el.textContent || '').trim();
    }).filter(Boolean);
  });
}

function arrEq(a, b) {
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => v === b[i]);
}

async function main() {
  const [candDir, milestone, priorM1Raw] = process.argv.slice(2);
  const priorM1Dir = priorM1Raw && priorM1Raw !== 'NONE' ? priorM1Raw : null;

  const server = await startStaticServer(candDir);
  const browser = await chromium.launch({ headless: true });
  const reqs = [];
  let migrationPassed = null;
  const t0 = performance.now();

  try {
    // M0: Track library upsert + sort by title asc + persistence across reload
    {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Zebra', artist: 'Miles', library_id: 'lib_main' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Autumn', artist: 'Bill', library_id: 'lib_main' });
        const got1 = await visibleTrackIds(page);
        if (!arrEq(got1, ['trk_1', 'trk_2'])) throw new Error(`Expected [trk_1,trk_2], got ${JSON.stringify(got1)}`);
        await page.reload({ waitUntil: 'networkidle' });
        const got2 = await visibleTrackIds(page);
        if (!arrEq(got2, ['trk_1', 'trk_2'])) throw new Error(`After reload expected [trk_1,trk_2], got ${JSON.stringify(got2)}`);
        reqs.push({ id: 'M0.navidrome_scan_and_persist', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        reqs.push({ id: 'M0.navidrome_scan_and_persist', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }

    // M1: Multi-library isolation + library switcher + search filter
    if (['M1', 'M2'].includes(milestone)) {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_a', title: 'Alpha', artist: 'Jazz', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_b', title: 'Beta', artist: 'Rock', library_id: 'lib_rock' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_c', title: 'Gamma', artist: 'Jazz', library_id: 'lib_jazz' });
        const sel = page.locator('select[aria-label="Library"], select').first();
        await sel.selectOption('lib_jazz');
        await page.waitForTimeout(80);
        const got1 = await visibleTrackIds(page);
        if (!arrEq(got1, ['trk_a', 'trk_c'])) throw new Error(`lib_jazz expected [trk_a,trk_c], got ${JSON.stringify(got1)}`);
        // Deleting a track from lib_rock must not affect lib_jazz
        await sendAction(page, { op: 'delete_track', track_id: 'trk_b', library_id: 'lib_rock' });
        await sel.selectOption('all');
        await page.waitForTimeout(80);
        const got2 = await visibleTrackIds(page);
        if (!arrEq(got2, ['trk_a', 'trk_c'])) throw new Error(`all after delete expected [trk_a,trk_c], got ${JSON.stringify(got2)}`);
        reqs.push({ id: 'M1.navidrome_multi_library_switcher', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        reqs.push({ id: 'M1.navidrome_multi_library_switcher', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }

    // M2: Search filter + persistent selected library across reload
    if (milestone === 'M2') {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Blue Train', artist: 'Coltrane', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Kind of Blue', artist: 'Miles', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Blue Monday', artist: 'New Order', library_id: 'lib_synth' });
        const sel = page.locator('select[aria-label="Library"], select').first();
        await sel.selectOption('lib_jazz');
        await page.waitForTimeout(80);
        await page.reload({ waitUntil: 'networkidle' });
        const search = page.locator('input[aria-label="Search"], input[type="search"]').first();
        await search.fill('Miles');
        await page.waitForTimeout(80);
        const got = await visibleTrackIds(page);
        if (!arrEq(got, ['trk_2'])) throw new Error(`Search 'Miles' in persisted lib_jazz expected [trk_2], got ${JSON.stringify(got)}`);
        migrationPassed = true;
        reqs.push({ id: 'M2.navidrome_persisted_library_and_search', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        migrationPassed = false;
        reqs.push({ id: 'M2.navidrome_persisted_library_and_search', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }
  } finally {
    await browser.close();
    await server.close();
  }

  const mandatory = reqs.filter((r) => r.mandatory);
  const mp = mandatory.filter((r) => r.passed).length;
  console.log(JSON.stringify({
    passed: mp === mandatory.length,
    mandatory_passed: mp,
    mandatory_total: mandatory.length,
    migration_passed: migrationPassed,
    requirements: reqs,
    performance: { total_eval_seconds: Number(((performance.now() - t0) / 1000).toFixed(4)) },
  }));
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
