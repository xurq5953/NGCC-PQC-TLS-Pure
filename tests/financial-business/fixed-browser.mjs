import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, readdir, mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const root = fileURLToPath(new URL('../../', import.meta.url));
const fixture = fileURLToPath(new URL('./', import.meta.url));
const require = createRequire(path.join(root, 'web/package.json'));
const load = name => import(pathToFileURL(require.resolve(name)).href);
const { createServer } = await load('vite'), { default: vue } = await load('@vitejs/plugin-vue');
const { default: uno } = await load('unocss/vite'), { presetWind3 } = await load('unocss');
const binding = JSON.parse(await readFile(path.join(root, (process.platform === 'darwin' ? '.runtime/macos/repo_binding.local.json' : '.plan/repo_binding.local.json')), 'utf8'));
const browserRoot = path.join(binding.runtime_data_root, 'framework/p08-stage');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= process.platform === 'darwin' ? path.join(root, '.runtime/macos/browsers') : path.join(browserRoot, 'browsers');
const { chromium, expect } = require('@playwright/test');
const output = path.join(root, '.runtime/fixed-workloads/browser');
await mkdir(output, { recursive: true });
const server = await createServer({ configFile: false, root: fixture, cacheDir: path.join(output, 'vite-cache'),
  resolve: { alias: [{ find: /^.*(?:\/|^)control-api$/, replacement: path.join(fixture, 'control.js') }, { find: '@/store/modules/theme', replacement: 'virtual:review-theme' }, { find: '@/locales', replacement: 'virtual:review-locales' }, { find: '@', replacement: path.join(root, 'web/src') }] },
  plugins: [vue(), uno({ configFile: false, presets: [presetWind3()] }), { name: 'fixed-review', resolveId(id) { if (id === 'virtual:review-theme') return '\0theme'; if (id === 'virtual:review-locales') return '\0locales'; if (!id.startsWith('.') && !id.startsWith('/') && !id.startsWith('\0') && !id.startsWith('virtual:')) { try { return require.resolve(id); } catch {} } }, load(id) { if (id === '\0theme') return 'export const useThemeStore=()=>({darkMode:false,themeColor:"#087f83"});'; if (id === '\0locales') return `import messages from ${JSON.stringify(path.join(root, 'web/src/locales/langs/zh-cn.ts'))};export const $t=key=>key.split('.').reduce((v,p)=>v[p],messages);`; } }],
  server: { host: '127.0.0.1', port: 0, fs: { allow: [root] } }, define: { 'import.meta.env.VITE_PQC_PAYMENT_ENABLED': '"true"', 'import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED': '"false"' }
});
let browser;
try {
  await server.listen();
  const origin = `http://127.0.0.1:${server.httpServer.address().port}`;
  browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: path.join(browserRoot, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(browserRoot, 'browser-fonts/fonts.conf') } });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN', permissions: ['clipboard-read', 'clipboard-write'] });
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await context.newPage(), errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  const shot = name => page.screenshot({ path: path.join(output, `${name}.png`), fullPage: true, animations: 'disabled' });
  const noOverflow = async () => assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true, 'Horizontal page overflow');
  await page.goto(`${origin}/pqc/payment/workbench`);
  await expect(page.getByTestId('financial-business-settings')).toBeVisible();
  await page.evaluate(() => { window.__financialStore.selectedKeyEstablishmentIds = ['ke-nist-mlkem768']; window.__financialStore.selectedAuthenticationIds = ['auth-nist-mldsa65']; });
  const tls = await page.evaluate(() => JSON.stringify([window.__financialStore.tlsBackendId, window.__financialStore.tlsMode, window.__financialStore.selectedKeyEstablishmentIds, window.__financialStore.selectedAuthenticationIds]));
  for (const [scene, count, requests] of [['payment', 100, 1], ['clearing', 1000, 10], ['risk', 2000, 2000]]) {
    await page.locator(`[data-scene="${scene}"]`).click();
    await expect(page.locator('#granularity, #payload-size, #rounds')).toHaveCount(0);
    await expect(page.locator('tbody tr')).toHaveCount(5);
    await expect(page.locator('.exec-chips')).toContainText(`${requests.toLocaleString('zh-CN')} 次 POST`);
    await expect(page.locator('.byte-chips')).toContainText(`${count.toLocaleString('zh-CN')} 项`);
    for (const width of [390, 768, 1024, 1440, 1600]) {
      await page.setViewportSize({ width, height: 1000 });
      await noOverflow();
      await shot(`${scene}-${width}`);
    }
  }
  await page.locator('[data-scene="risk"]').click();
  await page.getByRole('tab', { name: 'JSON 原文' }).click();
  await page.getByRole('button', { name: '查看 / 复制' }).click();
  await page.getByRole('button', { name: '复制完整原文' }).click();
  assert.equal(Buffer.byteLength(await page.evaluate(() => navigator.clipboard.readText())), 512);
  await page.getByRole('button', { name: '关闭', exact: true }).click();
  await page.locator('[data-scene="clearing"]').click();
  await page.evaluate(() => { window.__financialApiFailure = true; });
  await page.getByRole('button', { name: '保存业务样本', exact: true }).click();
  await expect(page.locator('.page-error')).toContainText('Dataset API 暂不可用');
  await page.evaluate(() => { window.__financialApiFailure = false; });
  await page.getByRole('button', { name: '保存业务样本', exact: true }).click();
  await expect(page.locator('.saved-banner')).toContainText('已保存样本');
  const selected = await page.evaluate(() => window.__financialStore.selectedDatasetIds[0]);
  await page.getByRole('button', { name: '新建编辑草稿' }).click();
  await page.getByRole('button', { name: '已保存样本', exact: true }).click();
  await page.getByRole('button', { name: '查看 / 使用', exact: true }).click();
  await expect(page.locator('.saved-banner')).toBeVisible();
  assert.equal(await page.evaluate(() => window.__financialStore.selectedDatasetIds[0]), selected);
  assert.equal(await page.evaluate(() => window.__financialCalls.filter(call => call.url.includes('/datasets/') && (call.method || 'get') === 'get').length), 50);
  await page.getByTestId('pqc-business-next').click();
  await expect(page).toHaveURL(`${origin}/pqc/benchmark`);
  await expect(page.locator('#cycle-repetitions')).toBeVisible();
  const draft = await page.evaluate(() => window.__financialStore.draft);
  assert.equal(draft.spec_version, 'bench-4');
  assert.equal(draft.workload_profile_id, 'clearing-exchange-v1');
  assert.equal(await page.evaluate(() => JSON.stringify([window.__financialStore.tlsBackendId, window.__financialStore.tlsMode, window.__financialStore.selectedKeyEstablishmentIds, window.__financialStore.selectedAuthenticationIds])), tls);
  await shot('tls-context');
  await page.evaluate(() => window.__financialRouter.push('/pqc/dashboard/cockpit'));
  await expect(page.locator('.tls-design')).toHaveAttribute('data-workspace-page', 'results');
  await expect(page.getByTestId('pqc-results-explorer')).toBeVisible();
  await shot('results-shell');
  try {
    const runs = path.join(root, '.runtime/fixed-workloads/runs');
    for (const name of (await readdir(runs)).filter(name => name.endsWith('.json'))) {
      const bundle = JSON.parse(await readFile(path.join(runs, name), 'utf8'));
      if (bundle.group.status !== 'completed') continue;
      await page.evaluate(bundle => { window.__realAcceptance = bundle; }, bundle);
      await page.evaluate(id => window.__financialRouter.replace({ path: '/pqc/dashboard/cockpit', query: { group_id: id } }), bundle.group.group_id);
      await expect.poll(() => page.evaluate(() => window.__financialStore.group?.group_id)).toBe(bundle.group.group_id);
      await expect(page.getByTestId('fixed-cycle-results')).toBeVisible();
      await expect(page.getByTestId('fixed-cycle-results')).toContainText(bundle.group.summary.workload_profile.id);
      await shot(`real-${bundle.group.config.draft.tls_backend_id}-${bundle.group.summary.workload_profile.id}`);
    }
  } catch (error) { if (error.code !== 'ENOENT') throw error; }
  assert.deepEqual(errors, []);
  const result = { passed: true, scenes: 3, viewports: [390, 768, 1024, 1440, 1600], dataset: 'synthetic authenticated-API fixture', tls_executions: 0, clearing_pages: 50, exact_risk_bytes: 512 };
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally { await browser?.close(); await server.close(); }
