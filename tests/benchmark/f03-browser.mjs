/** Read-only analysis/export verification against an already finished real group. */
import { createRequire } from 'node:module';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const root = fileURLToPath(new URL('../../', import.meta.url));
const require = createRequire(new URL('../../web/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const binding = JSON.parse(await readFile(path.join(root, (process.platform === 'darwin' ? '.runtime/macos/repo_binding.local.json' : '.plan/repo_binding.local.json')), 'utf8'));
const data = binding.runtime_data_root;
const actor = JSON.parse(await readFile(path.join(data, (process.platform === 'darwin' ? 'portable/login.json' : 'tls-payments/application-p10-main/actor.json')), 'utf8'));
const groupId = process.argv[2];
const axis = process.argv[3] ?? 'network';
if (!['network', 'auth'].includes(axis)) throw new Error('Expected network or auth comparison');
if (!/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(groupId ?? '')) throw new Error('Supply the finished F03 group UUID');
const stage = path.join(data, 'framework/p08-stage');
const browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: path.join(stage, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(stage, 'browser-fonts/fonts.conf') } });
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 900 }, locale: 'zh-CN' });
  page.on('pageerror', error => console.error('Browser exception:', error.message));
  let writes = 0;
  page.on('request', request => { if (new URL(request.url()).pathname.startsWith('/api/pqc/v1/bench') && request.method() !== 'GET') writes += 1; });
  await page.goto('http://127.0.0.1:19528/login?redirect=/pqc/benchmark');
  const form = page.locator('form').first();
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await page.waitForURL(url => url.pathname !== '/login');
  await expect(page.getByTestId('pqc-experiment-settings')).toBeVisible({ timeout: 30000 });
  if (axis === 'auth') {
    await expect(page.getByText('ML-DSA-65叶子认证 + ECDSA CA', { exact: true })).toBeVisible({ timeout: 30000 });
    const classic = page.getByRole('checkbox', { name: 'ECDSA P-256', exact: true });
    const pqc = page.getByRole('checkbox', { name: 'ML-DSA-65叶子认证 + ECDSA CA', exact: true });
    await expect(classic).toBeChecked();
    await expect(pqc).not.toBeChecked();
    await expect(pqc).toBeEnabled();
    for (const width of [1366, 820]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();
    }
    const preview = page.waitForResponse(response => {
      if (!response.url().endsWith('/api/pqc/v1/bench/preview') || response.request().method() !== 'POST') return false;
      const draft = response.request().postDataJSON();
      return (draft.tls_authentication_ids ?? draft.tlsAuthenticationIds)?.length === 2;
    });
    await pqc.check();
    const reply = await (await preview).json();
    expect(reply.data.caseCount ?? reply.data.case_count).toBe(2);
    await page.setViewportSize({ width: 1366, height: 900 });
  }
  writes = 0;
  await page.goto(`http://127.0.0.1:19528/pqc/benchmark?group_id=${groupId}`);
  try {
    await expect(page.getByText('总体对比', { exact: true })).toBeVisible({ timeout: 30000 });
  } catch (error) {
    console.error('Result page state:', (await page.locator('body').innerText()).slice(0, 5000));
    throw error;
  }
  await page.getByText('阶段分析', { exact: true }).click();
  await expect(page.getByRole('heading', { name: '算法耗时构成' })).toBeVisible();
  await page.getByText('详细数据', { exact: true }).click();
  if (axis === 'auth') {
    await expect(page.getByText('证书DER大小（叶子 / 发送链）', { exact: true })).toBeVisible();
    await expect(page.getByText(/mldsa65（绑定已验证）/).first()).toBeVisible();
  }
  await page.getByText('实际配置与计量方法', { exact: true }).click();
  await expect(page.getByText(/未采集TLS内部KEM/)).toBeVisible();
  for (const name of ['导出CSV', '导出组JSON']) {
    const wait = page.waitForEvent('download');
    await page.getByRole('button', { name, exact: true }).click();
    const download = await wait;
    expect(await download.failure()).toBeNull();
  }
  await page.getByText('总体对比', { exact: true }).click();
  await page.getByText('组合配置对比', { exact: true }).first().click();
  await page.getByText(axis === 'auth' ? '比较TLS认证' : '比较网络', { exact: true }).last().click();
  await page.keyboard.press('Escape');
  await expect(page.getByText('组合配置', { exact: true }).first()).toBeVisible();
  if (axis === 'auth') await expect(page.getByText('TLS身份认证阶段 P50 / P95', { exact: true })).toBeVisible();
  await page.locator('.n-select').filter({ hasText: '选择当前可比组合为基线' }).locator('.n-base-selection-label').click();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(page.locator('.n-select').filter({ hasText: '选择当前可比组合为基线' })).toHaveCount(0);
  await expect(page.getByText('相对耗时，越小越快', { exact: true })).toBeVisible();
  expect(writes).toBe(0);
  console.log(JSON.stringify({ group_id: groupId, tabs_opened: ['overall', 'stages', 'details'], export_downloads: 2, baseline_selected: true, comparison_axis: axis, benchmark_write_requests: writes }));
} finally { await browser.close(); }
