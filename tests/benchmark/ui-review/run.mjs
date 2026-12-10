import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { mkdir, writeFile } from 'node:fs/promises';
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
if (process.platform === 'darwin') process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(root, '.runtime/macos/browsers');
const { chromium, expect } = require('@playwright/test');
const output = path.join(root, '.runtime', process.env.PQC_UI_REVIEW_OUTPUT ?? 'ui-integration-review');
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
  server: { host: '127.0.0.1', port: 0, fs: { allow: [root] } }
});
let browser;
try {
  await server.listen();
  const address = server.httpServer.address();
  const origin = `http://127.0.0.1:${address.port}`;
  browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'zh-CN' });
  await context.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
  const shot = async name => {
    if (await page.locator('.tls-design').count()) await expect(page.locator('.tls-design .brand')).toHaveCount(1);
    else await expect(page.getByRole('link', { name: '后量子密码实验台' })).toHaveCount(1);
    await expect(page.locator('.pqc-lab .lab-header, .pqc-lab .lab-tabs, .pqc-lab nav')).toHaveCount(0);
    await expect(page.locator('.n-spin-body:visible')).toHaveCount(0);
    // Naive UI updates its tab wrapper height after the transition callback.
    await page.waitForTimeout(350);
    // The workspace is a fixed scrolling surface; expand it only for the capture.
    const saved = await page.evaluate(() => {
      const root = document.querySelector('.tls-design');
      if (!root) return null;
      const style = root.getAttribute('style');
      root.scrollTop = 0;
      root.style.position = 'relative';
      root.style.overflow = 'visible';
      window.scrollTo(0, 0);
      return style;
    });
    const screenshot = await page.screenshot({ path: path.join(output, `${name}.png`), fullPage: true, animations: 'disabled' });
    await page.evaluate(saved => {
      const root = document.querySelector('.tls-design');
      if (root) saved === null ? root.removeAttribute('style') : root.setAttribute('style', saved);
      window.scrollTo(0, 0);
    }, saved);
    return screenshot;
  };
  const noOverflow = async () => expect.poll(() => page.evaluate(() => { const root=document.querySelector('.tls-design')??document.documentElement; return root.scrollWidth<=root.clientWidth; })).toBe(true);
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(`${origin}/pqc/dashboard/cockpit?group_id=33333333-3333-4333-8333-333333333333`);
  await expect(page.locator('.heatmap-cell')).toHaveCount(12);
  const resultTabs = [['图表比较', 'overall'], ['耗时与吞吐', 'performance'], ['阶段分析', 'stages'], ['详细数据', 'details']];
  await expect(page.locator('.n-tabs-tab')).toHaveText(resultTabs.map(([name]) => name));
  const cdf = page.getByTestId('pqc-tls-cdf');
  const stages = page.getByRole('region', { name: '阶段分析', exact: true });
  const viewports = [1440, 1366, 1024, 768, 375];
  const captureTabs = async prefix => {
    for (const width of viewports) {
      await page.setViewportSize({ width, height: 1000 });
      for (const [name, key] of resultTabs) {
        await page.locator('.n-tabs-tab').filter({ hasText: name }).click();
        await noOverflow();
        if ([1440, 768, 375].includes(width)) await shot(`${prefix}${key}-${width}`);
      }
    }
  };
  await page.locator('[data-case-id="tls-3-2"]').click();
  await expect(cdf.locator('[data-cdf-case]')).toHaveCount(2);
  await expect(cdf.getByRole('heading')).toHaveText('TLS 握手耗时 CDF');
  await expect(cdf).toContainText('50 ms 延迟 · 1% 丢包');
  await expect(cdf).toContainText('5 个有效成功样本');
  await expect(cdf.locator('canvas').first()).toBeVisible();
  await captureTabs('');
  await page.locator('.n-tabs-tab').filter({ hasText: '图表比较' }).click();
  for (const count of [1, 2, 4, 8]) {
    await page.reload();
    await expect(page.locator('.heatmap-cell')).toHaveCount(12);
    for (let i = 1; i < count; i++) await page.locator(`[data-case-id="tls-${Math.floor(i / 3)}-${i % 3}"]`).click();
    await expect(cdf.locator('[data-cdf-case]')).toHaveCount(count);
    await expect(cdf.locator('.cdf-content')).toHaveAttribute('aria-busy', 'false');
    await expect(cdf.locator('canvas').first()).toBeVisible();
  }
  // Running experiments show progress only; completion replaces it in place.
  for (const percent of [0, 1, 25, 50, 99]) {
    await page.evaluate(async percent => { window.__reviewProgress = percent; await window.__reviewStore.openGroup('33333333-3333-4333-8333-333333333333'); }, percent);
    await expect(page.getByTestId('pqc-result-summary')).toHaveCount(0);
    const track = page.getByRole('progressbar', { name: '实验进度' });
    await expect(track).toHaveAttribute('aria-valuenow', String(percent));
    await expect.poll(() => track.evaluate(el => {
      const fraction = el.firstElementChild.getBoundingClientRect().width / el.getBoundingClientRect().width;
      return Math.abs(fraction * 100 - Number(el.getAttribute('aria-valuenow')));
    })).toBeLessThanOrEqual(1);
    assert.equal(await track.evaluate(el => el.getBoundingClientRect().height), 8);
    if (percent === 50) {
      for (const width of [1366, 375]) {
        await page.setViewportSize({ width, height: 1000 });
        await noOverflow();
        await shot(`running-progress-${width}`);
      }
    }
  }
  const progressTop = await page.getByTestId('pqc-experiment-progress').evaluate(el => el.offsetTop);
  await page.evaluate(async () => { window.__reviewProgress = 100; await window.__reviewStore.openGroup('33333333-3333-4333-8333-333333333333'); });
  await expect(page.getByTestId('pqc-experiment-progress')).toHaveCount(0);
  const resultSummary = page.getByTestId('pqc-result-summary');
  await expect(resultSummary).toHaveCount(1);
  await expect(resultSummary.locator('dt')).toHaveText(['实验组合', '成功 / 计划调用', '失败 / 超时', '已确认消息']);
  assert.equal(await resultSummary.evaluate(el => el.offsetTop), progressTop);
  assert.equal(await resultSummary.evaluate(el => el.parentElement.firstElementChild === el), true);
  for (const width of [1366, 375]) {
    await page.setViewportSize({ width, height: 1000 });
    await noOverflow();
    await shot(`completed-summary-${width}`);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.locator('.n-tabs-tab').filter({ hasText: '阶段分析' }).click();
  await expect(stages.locator('.stage-column-chart')).toHaveCount(3);
  await expect(stages.locator('.config-map > div')).toHaveCount(4);
  await expect(stages.locator('.stage-table tbody tr')).toHaveCount(4);
  await expect(stages).toContainText('未采集');
  const callsBeforePercentile = await page.evaluate(() => window.__reviewCalls.filter(call => call.method === 'post').length);
  await stages.getByText('P95', { exact: true }).click();
  await expect(stages.getByRole('heading', { name: '阶段指标明细 · P95' })).toBeVisible();
  assert.equal(await page.evaluate(() => window.__reviewCalls.filter(call => call.method === 'post').length), callsBeforePercentile);
  const signatures = await page.getByTestId('pqc-benchmark-comparison').locator('figcaption').evaluateAll(captions => captions.map(caption => [...caption.querySelectorAll('strong')].map(el => ({ size: getComputedStyle(el).fontSize, weight: getComputedStyle(el).fontWeight }))));
  for (const pair of signatures) assert.deepEqual(pair[0], pair[1]);
  await page.locator('.n-tabs-tab').filter({ hasText: '图表比较' }).click();
  await cdf.locator('[data-cdf-case]').first().getByRole('button', { name: '查看逐轮数据' }).click();
  await expect(page.getByTestId('pqc-sample-details').locator('tbody tr')).toHaveCount(6);
  assert.equal(errors.length, 0, errors.join('\n'));
  const result = { passed: true, viewports, real_routes: true, synthetic_data: true, live_api_calls: 0, console_errors: errors };
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally {
  await browser?.close();
  await server.close();
}
