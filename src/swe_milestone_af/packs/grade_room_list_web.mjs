#!/usr/bin/env bun
/**
 * Independent Playwright Chromium grader for Room List Web.
 * Completely independent of Exact's driver and framework internals:
 * both `none@web-vanilla` and `expo-exact` face identical accessible browser actions.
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
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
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
    const ext = path.extname(filePath);
    res.writeHead(200, { 'Content-Type': MIME[ext] || 'application/octet-stream' });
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

async function sendEvent(page, evt) {
  const payload = JSON.stringify(evt);
  const input = page.locator('[aria-label="Event JSON"], [data-testid="event-input"], input[type="text"], textarea').first();
  const btn = page.getByRole('button', { name: /Send Event/i }).first();
  if (await input.count() > 0 && await btn.count() > 0) {
    await input.fill(payload);
    await btn.click();
    await page.waitForTimeout(80);
    return;
  }
  const pushed = await page.evaluate((e) => {
    if (typeof window.__afPushEvent === 'function') {
      window.__afPushEvent(e);
      return true;
    }
    return false;
  }, evt);
  if (!pushed) {
    throw new Error('Neither accessible "Event JSON" + "Send Event" controls nor window.__afPushEvent found');
  }
  await page.waitForTimeout(80);
}

async function readVisibleRoomIds(page) {
  return await page.evaluate(() => {
    const tagged = Array.from(document.querySelectorAll('[data-room-id]')).filter((el) => {
      const s = getComputedStyle(el);
      return s.display !== 'none' && s.visibility !== 'hidden';
    });
    if (tagged.length > 0) {
      return tagged.map((el) => el.getAttribute('data-room-id'));
    }
    const items = Array.from(document.querySelectorAll('[role="listitem"], li')).filter((el) => {
      const s = getComputedStyle(el);
      return s.display !== 'none' && s.visibility !== 'hidden';
    });
    return items.map((el) => {
      const m = (el.textContent || '').match(/\b(rm_[a-z0-9_]+|r_[a-z0-9_]+|r\d+)\b/);
      return m ? m[1] : (el.textContent || '').trim();
    }).filter(Boolean);
  });
}

async function toggleUnread(page, wantChecked) {
  const cb = page.locator('input[type="checkbox"]').first();
  if (await cb.count() > 0) {
    const cur = await cb.isChecked();
    if (cur !== wantChecked) await cb.click();
    await page.waitForTimeout(80);
    return;
  }
  const btn = page.getByRole('button', { name: /Unread only/i }).first();
  if (await btn.count() > 0) {
    await btn.click();
    await page.waitForTimeout(80);
    return;
  }
  throw new Error('No accessible "Unread only" control found');
}

async function setSortMode(page, mode) {
  const sel = page.locator('select').first();
  if (await sel.count() > 0) {
    await sel.selectOption(mode);
    await page.waitForTimeout(80);
    return;
  }
  const label = mode === 'name' ? /Sort.*Name|Name/i : /Sort.*Activity|Activity/i;
  const btn = page.getByRole('button', { name: label }).first();
  if (await btn.count() > 0) {
    await btn.click();
    await page.waitForTimeout(80);
    return;
  }
  throw new Error(`No accessible sort control found for mode=${mode}`);
}

function arrEq(a, b) {
  return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => v === b[i]);
}

async function main() {
  const args = process.argv.slice(2);
  const candDir = args[0];
  const milestone = args[1];
  const priorM2Dir = args[2] && args[2] !== 'NONE' ? args[2] : null;

  const server = await startStaticServer(candDir);
  const browser = await chromium.launch({ headless: true });
  const reqs = [];
  let migrationPassed = null;
  const t0 = performance.now();

  try {
    // M0: Parity
    {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendEvent(page, { op: 'upsert_room', room_id: 'rm_z', name: 'Zulu', last_activity_ts: 500, unread: false });
        await sendEvent(page, { op: 'upsert_room', room_id: 'rm_a', name: 'Alpha', last_activity_ts: 500, unread: false });
        await sendEvent(page, { op: 'upsert_room', room_id: 'rm_m', name: 'Mike', last_activity_ts: 450, unread: true });
        const got1 = await readVisibleRoomIds(page);
        if (!arrEq(got1, ['rm_a', 'rm_z', 'rm_m'])) throw new Error(`Expected [rm_a,rm_z,rm_m], got ${JSON.stringify(got1)}`);
        await sendEvent(page, { op: 'upsert_room', room_id: 'rm_m', name: 'Mike', last_activity_ts: 900, unread: false });
        const got2 = await readVisibleRoomIds(page);
        if (!arrEq(got2, ['rm_m', 'rm_a', 'rm_z'])) throw new Error(`Expected [rm_m,rm_a,rm_z], got ${JSON.stringify(got2)}`);
        reqs.push({ id: 'M0.web_parity_insert_tie_replace', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        reqs.push({ id: 'M0.web_parity_insert_tie_replace', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }

    // M1: Unread filter
    if (['M1', 'M2', 'M3'].includes(milestone)) {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r1', name: 'Ops', last_activity_ts: 100, unread: false });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r2', name: 'Eng', last_activity_ts: 200, unread: true });
        await toggleUnread(page, true);
        const got1 = await readVisibleRoomIds(page);
        if (!arrEq(got1, ['r2'])) throw new Error(`After unread filter expected [r2], got ${JSON.stringify(got1)}`);
        await sendEvent(page, { op: 'upsert_room', room_id: 'r1', name: 'Ops', last_activity_ts: 250, unread: true });
        const got2 = await readVisibleRoomIds(page);
        if (!arrEq(got2, ['r1', 'r2'])) throw new Error(`After live unread event expected [r1,r2], got ${JSON.stringify(got2)}`);
        reqs.push({ id: 'M1.web_live_unread_filter', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        reqs.push({ id: 'M1.web_live_unread_filter', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }

    // M2: Persistent leave + reload + stale event no resurrection
    if (['M2', 'M3'].includes(milestone)) {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r1', name: 'General', last_activity_ts: 100, unread: true });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r2', name: 'Random', last_activity_ts: 200, unread: true });
        await toggleUnread(page, true);
        await sendEvent(page, { op: 'leave_room', room_id: 'r2', ts: 250 });
        await page.reload({ waitUntil: 'networkidle' });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r2', name: 'Random', last_activity_ts: 240, unread: true });
        const got1 = await readVisibleRoomIds(page);
        if (!arrEq(got1, ['r1'])) throw new Error(`After reload+stale event expected [r1], got ${JSON.stringify(got1)}`);
        reqs.push({ id: 'M2.web_leave_reload_stale', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        reqs.push({ id: 'M2.web_leave_reload_stale', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }

    // M3: Name sort + M2->M3 browser storage migration
    if (milestone === 'M3') {
      const ctx = await browser.newContext();
      const page = await ctx.newPage();
      const s0 = performance.now();
      try {
        if (!priorM2Dir) throw new Error('No prior M2 build provided for M2->M3 web migration');
        // Seed state with THIS lineage's actual M2 web artifact on the same origin
        server.setDir(priorM2Dir);
        await page.goto(server.url, { waitUntil: 'networkidle' });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r_zeta', name: 'Zeta', last_activity_ts: 500, unread: true });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r_alpha', name: 'Alpha', last_activity_ts: 100, unread: true });
        await sendEvent(page, { op: 'upsert_room', room_id: 'r_left', name: 'Left', last_activity_ts: 800, unread: true });
        await sendEvent(page, { op: 'leave_room', room_id: 'r_left', ts: 850 });
        await toggleUnread(page, true);
        const m2Got = await readVisibleRoomIds(page);
        if (!arrEq(m2Got, ['r_zeta', 'r_alpha'])) throw new Error(`M2 seed expected [r_zeta,r_alpha], got ${JSON.stringify(m2Got)}`);

        // Swap server to M3 artifact and reload on same origin -> existing users keep activity default + tombstone
        server.setDir(candDir);
        await page.reload({ waitUntil: 'networkidle' });
        const m3Init = await readVisibleRoomIds(page);
        if (!arrEq(m3Init, ['r_zeta', 'r_alpha'])) throw new Error(`M3 opening M2 state expected [r_zeta,r_alpha], got ${JSON.stringify(m3Init)}`);
        await sendEvent(page, { op: 'upsert_room', room_id: 'r_left', name: 'Left', last_activity_ts: 840, unread: true });
        const m3Stale = await readVisibleRoomIds(page);
        if (!arrEq(m3Stale, ['r_zeta', 'r_alpha'])) throw new Error(`M3 stale event resurrected r_left: ${JSON.stringify(m3Stale)}`);

        // Switch to name sort and reload
        await setSortMode(page, 'name');
        const m3Name = await readVisibleRoomIds(page);
        if (!arrEq(m3Name, ['r_alpha', 'r_zeta'])) throw new Error(`After name sort expected [r_alpha,r_zeta], got ${JSON.stringify(m3Name)}`);
        await page.reload({ waitUntil: 'networkidle' });
        const m3Reload = await readVisibleRoomIds(page);
        if (!arrEq(m3Reload, ['r_alpha', 'r_zeta'])) throw new Error(`Name sort did not persist across reload: ${JSON.stringify(m3Reload)}`);

        migrationPassed = true;
        reqs.push({ id: 'M3.web_migration_and_name_sort', mandatory: true, passed: true, detail: 'ok', elapsed_ms: Math.round(performance.now() - s0) });
      } catch (e) {
        migrationPassed = false;
        reqs.push({ id: 'M3.web_migration_and_name_sort', mandatory: true, passed: false, detail: String(e.message || e), elapsed_ms: Math.round(performance.now() - s0) });
      } finally {
        await ctx.close();
      }
    }
  } finally {
    await browser.close();
    await server.close();
  }

  const mandatory = reqs.filter((r) => r.mandatory);
  const mPassed = mandatory.filter((r) => r.passed).length;
  console.log(JSON.stringify({
    passed: mPassed === mandatory.length,
    mandatory_passed: mPassed,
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
