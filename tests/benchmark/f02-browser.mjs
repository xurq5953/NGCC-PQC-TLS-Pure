/** Read-only browser parity on the existing managed benchmark and legacy views. */
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { normalizeControl } from '../../web/src/service/pqc/generated/boundary.ts';
const root = fileURLToPath(new URL('../../', import.meta.url));
const require = createRequire(new URL('../../web/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const binding = JSON.parse(await readFile(path.join(root, (process.platform === 'darwin' ? '.runtime/macos/repo_binding.local.json' : '.plan/repo_binding.local.json')), 'utf8'));
const data = binding.runtime_data_root;
const actor = JSON.parse(await readFile(path.join(data, (process.platform === 'darwin' ? 'portable/login.json' : 'tls-payments/application-p10-main/actor.json')), 'utf8'));
const groupId = process.argv[2] ?? JSON.parse(await readFile(path.join(data, 'benchmark/active.json'), 'utf8')).group_id;
const stage = path.join(data, 'framework/p08-stage');
const browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: path.join(stage, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(stage, 'browser-fonts/fonts.conf') } });
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 900 }, locale: 'zh-CN' });
  let creates = 0; const summaries = [];
  page.on('response', async response => { const url = new URL(response.url()); if (url.pathname.startsWith('/api/pqc/v1/bench/experiments')) { if (response.request().method() === 'POST') creates += 1; if (url.pathname === `/api/pqc/v1/bench/experiments/${groupId}`) { try { summaries.push(normalizeControl(response.status(), await response.json()).summary); } catch {} } } });
  await page.goto('http://127.0.0.1:19528/login?redirect=/pqc/benchmark');
  const form = page.locator('form').first();
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await page.waitForURL(url => url.pathname !== '/login');
  await expect(page.getByTestId('pqc-experiment-settings')).toBeVisible({ timeout: 30000 });
  await expect(page.getByText('每组合重复次数（1–100）')).toBeVisible();
  for (const width of [1366, 820]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();
    expect(await page.getByTestId('pqc-experiment-settings').evaluate(el => el.scrollWidth > el.clientWidth)).toBe(false);
  }
  await page.goto(`http://127.0.0.1:19528/pqc/benchmark?group_id=${groupId}`);
  await expect(page.getByText('完整链路结果', { exact: true })).toBeVisible();
  await expect.poll(() => summaries.length).toBeGreaterThan(0);
  const generic = summaries.at(-1);
  await page.goto(`http://127.0.0.1:19528/pqc/payment/workbench?group_id=${groupId}`);
  await expect(page.getByText('完整链路结果', { exact: true })).toBeVisible();
  await expect.poll(() => summaries.length).toBeGreaterThan(1);
  expect(summaries.at(-1)).toEqual(generic);
  await page.goto('http://127.0.0.1:19528/pqc/payment/workbench?experiment_id=a6782b50-4d5c-4d03-a121-3c5c73590269');
  await expect(page.getByText('a6782b50-4d5c-4d03-a121-3c5c73590269', { exact: false }).first()).toBeVisible({ timeout: 30000 });
  expect(creates).toBe(0);
  console.log(JSON.stringify({ group_id: groupId, generic_payment_summary_equal: true, legacy_history_opened: true, widths: [1366, 820], created_experiments: creates }));
} finally { await browser.close(); }
