#!/usr/bin/env bun
/**
 * Independent Playwright Chromium grader for Navidrome Multi-Library Web M0-M8 pack
 * (grounded in navidrome/navidrome v0.57.0 -> v0.58.0 from DeepCommit-ai/SWE-Milestone-data).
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

const ORDER = ['M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'M7', 'M8'];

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
  await input.waitFor({ state: 'visible', timeout: 5000 });
  await input.fill(JSON.stringify(payload));
  await btn.click();
  await page.waitForTimeout(100);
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

async function expectTrackIds(page, expected, label, timeoutMs = 2200) {
  const deadline = Date.now() + timeoutMs;
  let last = [];
  while (Date.now() < deadline) {
    last = await visibleTrackIds(page);
    if (arrEq(last, expected)) return;
    await page.waitForTimeout(60);
  }
  throw new Error(`${label}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(last)}`);
}

async function selectByLabel(page, ariaLabel, value, timeoutMs = 2500) {
  let sel = page.locator(`select[aria-label="${ariaLabel}"]`).first();
  if (await sel.count() === 0) {
    sel = page.getByRole('combobox', { name: new RegExp(`^${ariaLabel}$`, 'i') }).first();
  }
  await sel.waitFor({ state: 'visible', timeout: timeoutMs });
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const hasOpt = await sel.evaluate((el, val) => Array.from(el.options || []).some((o) => o.value === val), value);
    if (hasOpt) break;
    await page.waitForTimeout(60);
  }
  await sel.selectOption(value);
  await page.waitForTimeout(100);
}

async function setFavoritesOnly(page, wantChecked) {
  const cb = page.locator('input[type="checkbox"][aria-label="Favorites only"], input[type="checkbox"]').first();
  if (await cb.count() > 0) {
    const cur = await cb.isChecked();
    if (cur !== wantChecked) await cb.click();
    await page.waitForTimeout(100);
    return;
  }
  const roleCb = page.getByRole('checkbox', { name: /Favorites only/i }).first();
  if (await roleCb.count() > 0) {
    const cur = (await roleCb.getAttribute('aria-checked')) === 'true';
    if (cur !== wantChecked) await roleCb.click();
    await page.waitForTimeout(100);
    return;
  }
  const btn = page.getByRole('button', { name: /Favorites only/i }).first();
  if (await btn.count() > 0) {
    const pressed = await btn.getAttribute('aria-pressed');
    if (pressed === null || (pressed === 'true') !== wantChecked) {
      await btn.click();
    }
    await page.waitForTimeout(100);
    return;
  }
  throw new Error('No accessible "Favorites only" checkbox or button found');
}

async function main() {
  const [candDir, milestone, priorRaw] = process.argv.slice(2);
  const priorDir = priorRaw && priorRaw !== 'NONE' ? priorRaw : null;
  const idx = ORDER.indexOf(milestone);
  if (idx < 0) throw new Error(`Unknown milestone: ${milestone}`);

  const server = await startStaticServer(candDir);
  const browser = await chromium.launch({ headless: true });
  const reqs = [];
  let migrationPassed = null;
  const t0 = performance.now();

  const runCheck = async (id, fn) => {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    const s0 = performance.now();
    try {
      await fn(page);
      reqs.push({ id, mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      return true;
    } catch (e) {
      reqs.push({ id, mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      return false;
    } finally {
      await ctx.close();
    }
  };

  try {
    // M0: Track scan + title sort asc + reload persistence
    await runCheck('M0.navidrome_scan_and_persist', async (page) => {
      await page.goto(server.url, { waitUntil: 'networkidle' });
      await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Zebra', artist: 'Miles', library_id: 'lib_main' });
      await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Autumn', artist: 'Bill', library_id: 'lib_main' });
      await expectTrackIds(page, ['trk_1', 'trk_2'], 'initial sort');
      await page.reload({ waitUntil: 'networkidle' });
      await expectTrackIds(page, ['trk_1', 'trk_2'], 'after reload');
    });

    // M1: Multi-library switcher + scoped delete
    if (idx >= 1) {
      await runCheck('M1.navidrome_multi_library_switcher', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_a', title: 'Alpha', artist: 'Jazz', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_b', title: 'Beta', artist: 'Rock', library_id: 'lib_rock' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_c', title: 'Gamma', artist: 'Jazz', library_id: 'lib_jazz' });
        await selectByLabel(page, 'Library', 'lib_jazz');
        await expectTrackIds(page, ['trk_a', 'trk_c'], 'lib_jazz filter');
        await sendAction(page, { op: 'delete_track', track_id: 'trk_b', library_id: 'lib_rock' });
        await selectByLabel(page, 'Library', 'all');
        await expectTrackIds(page, ['trk_a', 'trk_c'], 'all after scoped delete');
      });
    }

    // M2: Persistent selected library + live search
    if (idx >= 2) {
      await runCheck('M2.navidrome_persisted_library_and_search', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Blue Train', artist: 'Coltrane', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Kind of Blue', artist: 'Miles', library_id: 'lib_jazz' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Blue Monday', artist: 'New Order', library_id: 'lib_synth' });
        await selectByLabel(page, 'Library', 'lib_jazz');
        await page.reload({ waitUntil: 'networkidle' });
        const search = page.locator('input[aria-label="Search"], input[type="search"]').first();
        await search.waitFor({ state: 'visible', timeout: 3000 });
        await search.fill('Miles');
        await expectTrackIds(page, ['trk_2'], 'search Miles in persisted lib_jazz');
      });
    }

    // M3: Track tombstone / stale-scan protection across reload
    if (idx >= 3) {
      await runCheck('M3.navidrome_tombstone_stale_scan', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha', artist: 'A', library_id: 'lib_main', ts: 100 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Beta', artist: 'B', library_id: 'lib_main', ts: 100 });
        await sendAction(page, { op: 'delete_track', track_id: 'trk_1', library_id: 'lib_main', ts: 200 });
        await expectTrackIds(page, ['trk_2'], 'after tombstone delete');
        await page.reload({ waitUntil: 'networkidle' });
        // Stale scan_track (ts <= 200) must NOT resurrect trk_1
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha Stale', artist: 'A', library_id: 'lib_main', ts: 150 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha Equal', artist: 'A', library_id: 'lib_main', ts: 200 });
        await page.waitForTimeout(150);
        await expectTrackIds(page, ['trk_2'], 'stale scan must not resurrect');
        // Strictly newer scan_track (ts > 200) resurrects trk_1
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha Reborn', artist: 'A', library_id: 'lib_main', ts: 250 });
        await expectTrackIds(page, ['trk_1', 'trk_2'], 'newer scan re-adds track');
      });
    }

    // M4: Metadata normalization ("Unknown Album") + Artist filter composing with Library & Search
    if (idx >= 4) {
      await runCheck('M4.navidrome_metadata_and_artist_filter', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'So What', artist: 'Miles Davis', library_id: 'lib_jazz', album: '', year: 1959, duration_sec: 562 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Giant Steps', artist: 'John Coltrane', library_id: 'lib_jazz', album: 'Giant Steps', year: 1960, duration_sec: 283 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'So Real', artist: 'Miles Davis', library_id: 'lib_live', album: 'Live', year: 1964, duration_sec: 300 });
        await expectTrackIds(page, ['trk_2', 'trk_3', 'trk_1'], 'all tracks sorted by title');
        // Check Unknown Album normalization is rendered on trk_1
        const hasUnknown = await page.evaluate(() => {
          const el = document.querySelector('[data-track-id="trk_1"]');
          return !!el && /Unknown Album/i.test(el.textContent || '');
        });
        if (!hasUnknown) throw new Error('Expected blank album on trk_1 to be normalized and rendered as "Unknown Album"');
        await selectByLabel(page, 'Artist', 'Miles Davis');
        await expectTrackIds(page, ['trk_3', 'trk_1'], 'artist=Miles Davis');
        await selectByLabel(page, 'Library', 'lib_jazz');
        await expectTrackIds(page, ['trk_1'], 'artist=Miles Davis + lib_jazz');
      });
    }

    // M5: Favorites toggle + Sort selector (title | year_desc | duration_desc), persisted across reload
    if (idx >= 5) {
      await runCheck('M5.navidrome_favorites_and_sort', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Beta', artist: 'A', library_id: 'lib_1', year: 1990, duration_sec: 400 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Alpha', artist: 'B', library_id: 'lib_1', year: 2020, duration_sec: 180 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Gamma', artist: 'C', library_id: 'lib_1', year: 2005, duration_sec: 600 });
        await selectByLabel(page, 'Sort', 'year_desc');
        await expectTrackIds(page, ['trk_2', 'trk_3', 'trk_1'], 'sort=year_desc');
        await selectByLabel(page, 'Sort', 'duration_desc');
        await expectTrackIds(page, ['trk_3', 'trk_1', 'trk_2'], 'sort=duration_desc');
        await sendAction(page, { op: 'star_track', track_id: 'trk_1', starred: true });
        await sendAction(page, { op: 'star_track', track_id: 'trk_2', starred: true });
        await setFavoritesOnly(page, true);
        await expectTrackIds(page, ['trk_1', 'trk_2'], 'favorites + duration_desc');
        await page.reload({ waitUntil: 'networkidle' });
        await expectTrackIds(page, ['trk_1', 'trk_2'], 'persisted favorites + duration_desc after reload');
      });
    }

    // M6: Play stats (play_track) + most_played sort persisted across reload
    if (idx >= 6) {
      await runCheck('M6.navidrome_play_stats_and_most_played', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha', artist: 'A', library_id: 'lib_1', year: 2000, duration_sec: 200 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Beta', artist: 'B', library_id: 'lib_1', year: 2000, duration_sec: 200 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Gamma', artist: 'C', library_id: 'lib_1', year: 2000, duration_sec: 200 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_2', ts: 100 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_2', ts: 200 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_3', ts: 300 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_1', ts: 150 });
        await selectByLabel(page, 'Sort', 'most_played');
        // trk_2 (2 plays) > trk_3 (1 play, ts 300) > trk_1 (1 play, ts 150)
        await expectTrackIds(page, ['trk_2', 'trk_3', 'trk_1'], 'sort=most_played');
        await page.reload({ waitUntil: 'networkidle' });
        await expectTrackIds(page, ['trk_2', 'trk_3', 'trk_1'], 'persisted most_played after reload');
      });
    }

    // M7: Smart playlists composing with sort and reload persistence
    if (idx >= 7) {
      await runCheck('M7.navidrome_smart_playlists', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha', artist: 'A', library_id: 'lib_jazz', year: 2001, duration_sec: 200 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Beta', artist: 'B', library_id: 'lib_jazz', year: 2002, duration_sec: 200 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Gamma', artist: 'C', library_id: 'lib_rock', year: 2003, duration_sec: 200 });
        await sendAction(page, { op: 'star_track', track_id: 'trk_1', starred: true });
        await sendAction(page, { op: 'star_track', track_id: 'trk_2', starred: true });
        await sendAction(page, { op: 'star_track', track_id: 'trk_3', starred: true });
        await sendAction(page, { op: 'play_track', track_id: 'trk_1', ts: 10 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_1', ts: 20 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_2', ts: 30 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_3', ts: 40 });
        await sendAction(page, { op: 'play_track', track_id: 'trk_3', ts: 50 });
        await sendAction(page, {
          op: 'create_playlist',
          playlist_id: 'pl_top_jazz',
          name: 'Top Jazz Favs',
          min_plays: 2,
          favorites_only: true,
          library_id: 'lib_jazz',
        });
        await selectByLabel(page, 'Playlist', 'pl_top_jazz');
        await expectTrackIds(page, ['trk_1'], 'smart playlist pl_top_jazz');
        await page.reload({ waitUntil: 'networkidle' });
        await expectTrackIds(page, ['trk_1'], 'persisted smart playlist after reload');
      });
    }

    // M8: Track pinning + real M7->M8 persisted state migration continuity
    if (idx >= 8) {
      await runCheck('M8.navidrome_pin_track_order_and_filters', async (page) => {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_1', title: 'Alpha', artist: 'A', library_id: 'lib_jazz', year: 2022, duration_sec: 120 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_2', title: 'Zebra', artist: 'B', library_id: 'lib_jazz', year: 1980, duration_sec: 500 });
        await sendAction(page, { op: 'scan_track', track_id: 'trk_3', title: 'Middle', artist: 'C', library_id: 'lib_rock', year: 2010, duration_sec: 300 });
        await sendAction(page, { op: 'pin_track', track_id: 'trk_2', pinned: true });
        await sendAction(page, { op: 'pin_track', track_id: 'trk_3', pinned: true });
        // Default title sort: pinned first (Middle < Zebra), then unpinned (Alpha)
        await expectTrackIds(page, ['trk_3', 'trk_2', 'trk_1'], 'pinned first under title sort');
        // Respect active Library filter even for pinned tracks
        await selectByLabel(page, 'Library', 'lib_jazz');
        await expectTrackIds(page, ['trk_2', 'trk_1'], 'pinned respects lib_jazz filter');
        await page.reload({ waitUntil: 'networkidle' });
        await expectTrackIds(page, ['trk_2', 'trk_1'], 'pinned + library persisted after reload');
      });

      if (priorDir) {
        const okMig = await runCheck('M8.navidrome_m7_to_m8_state_migration', async (page) => {
          // 1. Seed browser storage on the prior M7 build
          server.setDir(priorDir);
          await page.goto(server.url, { waitUntil: 'networkidle' });
          await sendAction(page, { op: 'scan_track', track_id: 'trk_old_1', title: 'Alpha Old', artist: 'Miles', library_id: 'lib_jazz', year: 1959, duration_sec: 300, ts: 100 });
          await sendAction(page, { op: 'scan_track', track_id: 'trk_old_2', title: 'Zebra Old', artist: 'Coltrane', library_id: 'lib_jazz', year: 1965, duration_sec: 420, ts: 100 });
          await sendAction(page, { op: 'scan_track', track_id: 'trk_gone', title: 'Deleted Old', artist: 'Gone', library_id: 'lib_jazz', year: 1970, duration_sec: 100, ts: 100 });
          await sendAction(page, { op: 'delete_track', track_id: 'trk_gone', library_id: 'lib_jazz', ts: 200 });
          await sendAction(page, { op: 'star_track', track_id: 'trk_old_1', starred: true });
          await sendAction(page, { op: 'star_track', track_id: 'trk_old_2', starred: true });
          await sendAction(page, { op: 'play_track', track_id: 'trk_old_1', ts: 500 });
          await sendAction(page, { op: 'play_track', track_id: 'trk_old_1', ts: 501 });
          await sendAction(page, {
            op: 'create_playlist',
            playlist_id: 'pl_legacy',
            name: 'Legacy Favs',
            min_plays: 0,
            favorites_only: true,
            library_id: 'lib_jazz',
          });
          await selectByLabel(page, 'Playlist', 'pl_legacy');
          await selectByLabel(page, 'Sort', 'most_played');
          await expectTrackIds(page, ['trk_old_1', 'trk_old_2'], 'M7 seeded state');

          // 2. Upgrade origin to M8 candidate build with the SAME browser storage
          server.setDir(candDir);
          await page.goto(server.url, { waitUntil: 'networkidle' });
          await expectTrackIds(page, ['trk_old_1', 'trk_old_2'], 'M8 loaded M7 persisted tracks/playlist/sort');

          // 3. Stale scan must still respect M7 tombstone
          await sendAction(page, { op: 'scan_track', track_id: 'trk_gone', title: 'Ghost', artist: 'Gone', library_id: 'lib_jazz', ts: 150 });
          await page.waitForTimeout(150);
          await expectTrackIds(page, ['trk_old_1', 'trk_old_2'], 'M8 respected M7 tombstone');

          // 4. Pinning trk_old_2 jumps it above trk_old_1 even under most_played sort and survives reload
          await sendAction(page, { op: 'pin_track', track_id: 'trk_old_2', pinned: true });
          await expectTrackIds(page, ['trk_old_2', 'trk_old_1'], 'M8 pin overrides most_played on migrated state');
          await page.reload({ waitUntil: 'networkidle' });
          await expectTrackIds(page, ['trk_old_2', 'trk_old_1'], 'M8 pin persists after reload');
        });
        migrationPassed = okMig;
      }
    }
  } finally {
    server.setDir(candDir);
    await browser.close();
    await server.close();
  }

  const mandatory = reqs.filter((r) => r.mandatory);
  const mp = mandatory.filter((r) => r.passed).length;
  console.log(JSON.stringify({
    passed: mp === mandatory.length && mandatory.length > 0,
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
