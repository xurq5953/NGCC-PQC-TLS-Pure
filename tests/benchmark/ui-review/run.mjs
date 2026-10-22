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
const output = path.join(root, pure ? '.runtime/ui-integration-review-pure' : '.runtime/ui-integration-review');
await mkdir(output, { recursive: true });
const server = await createServer({
  configFile: false, root: fixture, cacheDir: path.join(root, '.runtime/ui-review-vite'),
  resolve: { alias: [
    { find: /^.*(?:\/|^)control-api$/, replacement: path.join(fixture, 'control.js') },
    { find: '@/store/modules/theme', replacement: 'virtual:review-theme' },
    { find: '@', replacement: path.join(root, 'web/src') }
  ] },
  plugins: [vue(), uno({ configFile: false, presets: [presetWind3()] }), {
    name: 'review-only-dependencies',
    resolveId(id) {
      if (id === 'virtual:review-theme') return '\0review-theme';
      if (!id.startsWith('.') && !id.startsWith('/') && !id.startsWith('\0') && !id.startsWith('virtual:')) {
        try { return require.resolve(id); } catch { /* Vite resolves workspace source files. */ }
      }
    },
    load(id) { if (id === '\0review-theme') return 'export const useThemeStore = () => ({ darkMode: false, themeColor: "#2455db" });'; }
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
    await expect(page.locator('.n-spin-body:visible')).toHaveCount(0);
    // Naive UI updates its tab wrapper height after the transition callback.
    await page.waitForTimeout(350);
    return page.screenshot({ path: path.join(output, `${name}.png`), fullPage: true, animations: 'disabled' });
  };
  const noOverflow = async () => expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.goto(`${origin}${pure ? '/pqc/benchmark' : '/pqc/payment/workbench'}`);
  await expect(page.getByTestId('pqc-business-next')).toBeEnabled({ timeout: 60000 });
  await shot('business-desktop');
  await page.getByTestId('pqc-business-next').click();
  await expect(page).toHaveURL(/\/pqc\/benchmark(?:\?step=tls)?$/);
  await expect(page.getByTestId('pqc-signature-cards')).toBeVisible();
  await expect(page.locator('.signature-option')).toHaveCount(8);
  await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
  await noOverflow();
  await shot('settings-desktop');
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
  const calls = await page.evaluate(() => window.__reviewCalls);
  assert.equal(calls.filter(call => call.method === 'post' && call.url.endsWith('/experiments')).length, 1);
  assert.equal(calls.filter(call => call.url.includes('/api/pqc/v1/') && !call.url.includes('/bench/')).length, 0);
  assert.equal(errors.length, 0, errors.join('\n'));
  await page.goto(`${origin}/pqc/dashboard/cockpit?group_id=11111111-1111-4111-8111-111111111111&dark=1`);
  await expect(page.getByTestId('pqc-benchmark-comparison')).toBeVisible();
  await noOverflow();
  await shot('results-dark-mobile');
  assert.equal(errors.length, 0, errors.join('\n'));
  const result = { passed: true, viewports: [1440, 390], real_routes: true, synthetic_data: true, simulated_creates: 1, live_api_calls: 0, console_errors: errors };
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally {
  await browser?.close();
  await server.close();
}
