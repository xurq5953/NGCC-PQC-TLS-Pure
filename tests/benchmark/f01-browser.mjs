/** F01 bounded browser verification against the managed main instance. */
import { createRequire } from 'node:module';
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { normalizeControl } from '../../web/src/service/pqc/generated/boundary.ts';

const root = fileURLToPath(new URL('../../', import.meta.url));
const require = createRequire(new URL('../../web/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const binding = JSON.parse(await readFile(path.join(root, (process.platform === 'darwin' ? '.runtime/macos/repo_binding.local.json' : '.plan/repo_binding.local.json')), 'utf8'));
const dataRoot = binding.runtime_data_root;
const actorPath = path.join(dataRoot, (process.platform === 'darwin' ? 'portable/login.json' : 'tls-payments/application-p10-main/actor.json'));
const actor = JSON.parse(await readFile(actorPath, 'utf8'));
const output = path.join(root, '.runtime/benchmark-f01');
await mkdir(output, { recursive: true, mode: 0o700 });
const browserStage = path.join(dataRoot, 'framework/p08-stage');
const browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: path.join(browserStage, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(browserStage, 'browser-fonts/fonts.conf') } });
const observations = { created_datasets: 0, submitted_groups: 0, experiment_id: null, historical_group_opened: null, cases: [], layouts: [] };
try {
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 }, locale: 'zh-CN', serviceWorkers: 'block' });
  const page = await context.newPage();
  let options;
  let history;
  let group;
  let results;
  page.on('response', async response => {
    const url = new URL(response.url());
    const method = response.request().method();
    const prefix = '/api/v1/business/pqc/v1';
    if (!url.pathname.startsWith(prefix)) return;
    try {
      const value = normalizeControl(response.status(), await response.json());
      if (url.pathname.endsWith('/experiment-options')) options = value;
      if (method === 'POST' && url.pathname === `${prefix}/datasets`) observations.created_datasets += value.datasets.length;
      if (method === 'POST' && url.pathname === `${prefix}/experiments`) { observations.submitted_groups += 1; observations.experiment_id = value.experiment_id; }
      if (method === 'GET' && url.pathname === `${prefix}/experiments`) history = value;
      if (method === 'GET' && observations.experiment_id && url.pathname === `${prefix}/experiments/${observations.experiment_id}`) group = value;
      if (method === 'GET' && observations.experiment_id && url.pathname === `${prefix}/experiments/${observations.experiment_id}/results`) results = value;
    } catch { /* An error remains visible through the real page and assertions. */ }
  });
  await page.goto('http://127.0.0.1:19528/login?redirect=/pqc/payment/workbench');
  const form = page.locator('form').first();
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await page.waitForURL(url => url.pathname !== '/login');
  await expect(page.getByTestId('pqc-experiment-settings')).toBeVisible({ timeout: 30000 });
  await expect.poll(() => options?.key_establishments?.filter(item => item.available).length, { timeout: 30000 }).toBe(2);
  expect(observations.created_datasets).toBe(0);
  expect(observations.submitted_groups).toBe(0);
  for (const item of options.key_establishments.filter(item => item.available)) await page.getByRole('checkbox', { name: item.label, exact: true }).check();
  await page.getByRole('button', { name: '更多参数', exact: true }).click();
  await expect(page.getByText('消息签名参数', { exact: true })).toBeVisible();
  await page.locator('.n-drawer-header__close').last().click();
  await expect(page.getByText('消息签名参数', { exact: true })).not.toBeVisible();
  for (const width of [1366, 820]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();
    await expect.poll(() => page.getByTestId('pqc-experiment-start').evaluate(el => {
      const rect = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    })).toBe(true);
    const horizontalOverflow = await page.getByTestId('pqc-experiment-settings').evaluate(el => el.scrollWidth > el.clientWidth);
    expect(horizontalOverflow).toBe(false);
    await page.getByText(actor.username, { exact: true }).evaluateAll(nodes => nodes.forEach(node => { node.style.visibility = 'hidden'; }));
    await page.screenshot({ path: path.join(output, `settings-${width}.png`) });
    observations.layouts.push({ width, horizontalOverflow, start_button_visible: true });
  }
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.getByTestId('pqc-experiment-start').click();
  await page.waitForURL(url => url.searchParams.has('experiment_id'), { timeout: 60000 });
  await expect.poll(() => group?.status, { timeout: 180000, intervals: [1000] }).toBe('COMPLETED');
  await expect.poll(() => results?.items?.length, { timeout: 15000 }).toBe(2);
  expect(observations.created_datasets).toBe(1);
  expect(observations.submitted_groups).toBe(1);
  observations.cases = results.items.map(item => ({ key_establishment_id: item.key_establishment.key_establishment_id, observed_groups: item.observed_groups, status: item.run_state, counts: item.counts, tls_phase_observed_ms: item.result?.timings.tls_phase_observed_ms }));
  for (const item of observations.cases) { expect(item.counts.accepted).toBe(100); expect(item.observed_groups.length).toBeGreaterThan(0); }
  const old = history?.items?.find(item => item.experiment_id !== observations.experiment_id);
  if (!old) throw new Error('No earlier history available for F01 history verification');
  const creates = observations.submitted_groups;
  await page.getByRole('button', { name: '实验历史', exact: true }).click();
  await page.getByText('已保存实验组', { exact: true }).click();
  await page.getByRole('button', { name: old.experiment_id, exact: true }).click();
  await expect(page.getByTestId('pqc-experiment-results')).toContainText(old.experiment_id);
  expect(observations.submitted_groups).toBe(creates);
  observations.historical_group_opened = old.experiment_id;
  await writeFile(path.join(output, 'observation.json'), JSON.stringify(observations, null, 2), { mode: 0o600 });
  console.log(JSON.stringify(observations));
} catch (error) {
  let message = error instanceof Error ? error.message : 'Browser verification failed';
  for (const secret of [actor.username, actor.password]) message = message.replaceAll(secret, '[REDACTED]');
  await writeFile(path.join(output, 'failure.json'), JSON.stringify({ ...observations, error: message }), { mode: 0o600 });
  console.error(message);
  process.exitCode = 1;
} finally { await browser.close(); }
