import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const fixture = fileURLToPath(new URL('./', import.meta.url));
const require = createRequire(path.join(root, 'web/package.json'));
const load = name => import(pathToFileURL(require.resolve(name)).href);
const { createServer } = await load('vite');
const { default: vue } = await load('@vitejs/plugin-vue');
const { default: uno } = await load('unocss/vite');
const { presetWind3 } = await load('unocss');
const binding = JSON.parse(await readFile(path.join(root, '.plan/repo_binding.local.json'), 'utf8'));
const browserRoot = path.join(binding.runtime_data_root, 'framework/p08-stage');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(browserRoot, 'browsers');
const { chromium, expect } = require('@playwright/test');
const pure = process.env.VITE_PQC_PAYMENT_ENABLED === 'false';
const tlsOnly = process.env.PQC_UI_TLS_RESULTS_ONLY === '1';
const reviewFolder = tlsOnly ? 'tls-result-review' : pure ? 'ui-integration-review-pure' : 'ui-integration-review';
const output = path.join(root, '.runtime', reviewFolder);
await mkdir(output, { recursive: true });
const server = await createServer({
  configFile: false, root: fixture, cacheDir: path.join(root, '.runtime/ui-review-vite'),
  resolve: { alias: [
    { find: /^.*(?:\/|^)control-api$/, replacement: path.join(fixture, 'control.js') },
    { find: '@/store/modules/theme', replacement: 'virtual:review-theme' },
    { find: '@/locales', replacement: 'virtual:review-locales' },
    { find: '@', replacement: path.join(root, 'web/src') }
  ] },
  plugins: [vue(), uno({ configFile: false, presets: [presetWind3()] }), {
    name: 'review-only-dependencies',
    resolveId(id) {
      if (id === 'virtual:review-theme') return '\0review-theme';
      if (id === 'virtual:review-locales') return '\0review-locales';
      if (!id.startsWith('.') && !id.startsWith('/') && !id.startsWith('\0') && !id.startsWith('virtual:')) {
        try { return require.resolve(id); } catch { /* Vite resolves workspace source files. */ }
      }
    },
    load(id) {
      if (id === '\0review-theme') return 'export const useThemeStore = () => ({ darkMode: false, themeColor: "#2455db" });';
      if (id === '\0review-locales') return `import messages from ${JSON.stringify(path.join(root, 'web/src/locales/langs/zh-cn.ts'))}; export const $t = key => key.split('.').reduce((value, part) => value[part], messages);`;
    }
  }],
  server: { host: '127.0.0.1', port: 0, fs: { allow: [root] } },
  define: { 'import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED': JSON.stringify('false'), 'import.meta.env.VITE_PQC_PAYMENT_ENABLED': JSON.stringify(pure ? 'false' : 'true') }
});
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  const origin = `http://127.0.0.1:${address.port}`;
  browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: {
    ...process.env, LD_LIBRARY_PATH: path.join(browserRoot, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(browserRoot, 'browser-fonts/fonts.conf')
  } });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' });
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  const shot = async name => {
    await expect(page.getByRole('link', { name: '后量子密码实验台' })).toHaveCount(1);
    await expect(page.locator('.pqc-lab .lab-header, .pqc-lab .lab-tabs, .pqc-lab nav')).toHaveCount(0);
    await expect(page.locator('.n-spin-body:visible')).toHaveCount(0);
    // Naive UI updates its tab wrapper height after the transition callback.
    await page.waitForTimeout(350);
    return page.screenshot({ path: path.join(output, `${name}.png`), fullPage: true, animations: 'disabled' });
  };
  const noOverflow = async () => expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${origin}/pqc/dashboard/cockpit?group_id=33333333-3333-4333-8333-333333333333`);
  await expect(page.locator('.heatmap-cell')).toHaveCount(12);
  await page.locator('[data-case-id="tls-3-2"]').click();
  const cdf = page.getByTestId('pqc-tls-cdf');
  await expect(cdf.getByRole('heading')).toHaveText('ML-DSA-87 / X25519MLKEM768');
  await expect(cdf).toContainText('50 ms 延迟 · 1% 丢包');
  await expect(cdf).toContainText('5 个有效成功样本');
  await expect(cdf.locator('canvas').first()).toBeVisible();
  await noOverflow();
  await shot('tls-results-desktop');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('[data-case-id="tls-2-1"]').click();
  await expect(cdf.getByRole('heading')).toHaveText('ML-DSA-65 / X25519MLKEM768');
  await expect(cdf.getByRole('heading')).toBeInViewport();
  await expect(cdf).toContainText('5 个有效成功样本');
  await noOverflow();
  await shot('tls-results-mobile');
  await cdf.getByRole('button', { name: '查看逐轮数据' }).click();
  await expect(page.getByTestId('pqc-sample-details').locator('tbody tr')).toHaveCount(6);
  if (!tlsOnly) {
    await page.goto(`${origin}${pure ? '/pqc/benchmark' : '/pqc/payment/workbench'}`);
    await expect(page.getByTestId('pqc-business-next')).toBeEnabled({ timeout: 60000 });
    await expect(page.getByRole('navigation', { name: '实验导航' })).toHaveCount(0);
    await expect(page.locator('.pqc-lab .lab-header, .pqc-lab .lab-tabs')).toHaveCount(0);
    await expect(page.locator('.n-input-number input')).toHaveCount(0);
    await page.getByText('自定义', { exact: true }).click();
    await expect(page.locator('.n-input-number input')).toHaveCount(1);
    await page.locator('.n-input-number input').fill('7');
    await page.locator('.n-input-number input').blur();
    await expect(page.getByText('每组合计划处理 700 条', { exact: false })).toBeVisible();
    await page.getByText('5 次', { exact: true }).click();
    await expect(page.locator('.n-input-number input')).toHaveCount(0);
    await shot('business-desktop');
    await page.setViewportSize({ width: 390, height: 844 });
    await noOverflow();
    await shot('business-mobile');
    await page.getByRole('button', { name: '查看 / 选择数据' }).click();
    await expect(page.getByText('新建通用测试数据', { exact: true })).toBeVisible();
    await shot('datasets-mobile');
    await page.keyboard.press('Escape');
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByTestId('pqc-business-next').click();
    await expect(page).toHaveURL(/\/pqc\/benchmark(?:\?step=tls)?$/);
    await expect(page.getByTestId('pqc-signature-cards')).toBeVisible();
    await expect(page.getByRole('group', { name: '签名算法算法', exact: true }).getByRole('button', { name: 'ML-DSA', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '移除 ML-DSA-65', exact: true })).toBeVisible();
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    await noOverflow();
    await shot('settings-desktop');
    await page.getByRole('button', { name: '查看全部组合' }).click();
    await shot('combinations-desktop');
    await page.keyboard.press('Escape');
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();
    await noOverflow();
    await shot('settings-mobile');
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.getByTestId('pqc-experiment-start').click();
    await expect(page).toHaveURL(/\/pqc\/dashboard\/cockpit\?group_id=/);
    await expect(page.getByTestId('pqc-benchmark-comparison')).toBeVisible();
    await expect(page.locator('.heatmap-cell')).toHaveCount(14);
    await noOverflow();
    await shot('results-desktop');
    await page.getByText('条形对比', { exact: true }).click();
    await expect(page.getByTestId('pqc-experiment-chart').locator('svg')).toBeVisible();
    await shot('results-bars');
    await page.getByText('阶段分析', { exact: true }).click();
    await shot('stages-desktop');
    await page.getByText('图表比较', { exact: true }).click();
    await page.getByText('矩阵热图', { exact: true }).click();
    await page.locator('.heatmap-cell').first().click();
    await expect(page.getByTestId('pqc-sample-details')).toBeVisible();
    await expect(page.getByTestId('pqc-sample-details').locator('tbody tr')).toHaveCount(5);
    await expect(page.getByTestId('pqc-sample-details')).toContainText('9007199254740993');
    await shot('details-desktop');
    const downloadPromise = page.waitForEvent('download');
    await page.getByRole('button', { name: '导出CSV' }).click();
    assert.equal((await downloadPromise).suggestedFilename(), 'synthetic.csv');
    await page.setViewportSize({ width: 390, height: 844 });
    await noOverflow();
    await shot('details-mobile');
    await page.getByText('图表比较', { exact: true }).click();
    await noOverflow();
    await shot('results-mobile');
    await page.getByRole('button', { name: '新建实验', exact: true }).click();
    await expect(page.getByTestId('pqc-business-next')).toBeVisible();
    const calls = await page.evaluate(() => window.__reviewCalls);
    assert.equal(calls.filter(call => call.method === 'post' && call.url.endsWith('/experiments')).length, 1);
    assert.equal(calls.filter(call => call.url.includes('/api/pqc/v1/') && !call.url.includes('/bench/')).length, 0);
    assert.equal(errors.length, 0, errors.join('\n'));
    await page.goto(`${origin}/pqc/dashboard/cockpit?group_id=11111111-1111-4111-8111-111111111111&dark=1`);
    await expect(page.getByTestId('pqc-benchmark-comparison')).toBeVisible();
    await noOverflow();
    await shot('results-dark-mobile');
  }
  assert.equal(errors.length, 0, errors.join('\n'));
  const result = { passed: true, viewports: [1440, 390], real_routes: true, synthetic_data: true, simulated_creates: tlsOnly ? 0 : 1, live_api_calls: 0, console_errors: errors };
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally {
  await browser?.close();
  await server.close();
}
