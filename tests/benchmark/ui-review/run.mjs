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
    if (await page.locator('.tls-design').count()) await expect(page.locator('.tls-design .brand')).toHaveCount(1);
    else await expect(page.getByRole('link', { name: '后量子密码实验台' })).toHaveCount(1);
    await expect(page.locator('.pqc-lab .lab-header, .pqc-lab .lab-tabs, .pqc-lab nav')).toHaveCount(0);
    await expect(page.locator('.n-spin-body:visible')).toHaveCount(0);
    // Naive UI updates its tab wrapper height after the transition callback.
    await page.waitForTimeout(350);
    return page.screenshot({ path: path.join(output, `${name}.png`), fullPage: true, animations: 'disabled' });
  };
  const noOverflow = async () => expect.poll(() => page.evaluate(() => { const root=document.querySelector('.tls-design')??document.documentElement; return root.scrollWidth<=root.clientWidth; })).toBe(true);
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
  await page.getByText('阶段分析', { exact: true }).click();
  const stages = page.getByRole('region', { name: '阶段分析', exact: true });
  const chart = stages.getByRole('region', { name: /算法阶段对比/ });
  await expect(stages.getByRole('heading', { name: 'P50 耗时与占比' })).toBeVisible();
  await expect(chart.locator('thead strong')).toHaveCount(3);
  await expect(chart.locator('tbody tr.total td').first()).toContainText('10 ms');
  await stages.screenshot({ path: path.join(output, 'stage-analysis-preview.png'), animations: 'disabled' });
  await stages.getByText('P95', { exact: true }).click();
  await expect(chart.locator('tbody tr.total td').first()).toContainText('20 ms');
  await stages.getByRole('button', { name: '选择组合', exact: true }).click();
  await stages.getByRole('button', { name: '全选', exact: true }).click();
  await expect(chart.locator('thead strong')).toHaveCount(12);
  await stages.getByRole('button', { name: '收起选择', exact: true }).click();
  await expect(stages).toContainText('传输阶段');
  await noOverflow();
  await shot('tls-stages-desktop');
  await page.setViewportSize({ width: 390, height: 844 });
  await stages.getByRole('button', { name: '向右查看组合' }).click();
  await expect.poll(() => chart.evaluate(el => el.scrollLeft)).toBeGreaterThan(0);
  await noOverflow();
  await shot('tls-stages-mobile');
  await stages.getByRole('button', { name: '选择组合', exact: true }).click();
  await stages.getByRole('button', { name: '清空', exact: true }).click();
  await expect(stages.getByText('勾选上方组合开始对比')).toBeVisible();
  await stages.getByRole('checkbox').nth(1).check();
  await expect(chart.locator('thead strong')).toHaveCount(1);
  await expect(chart.locator('tbody tr.total td')).toContainText('传输阶段');
  await page.getByText('图表比较', { exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.locator('[data-case-id="tls-2-1"]').click();
  await expect(cdf.getByRole('heading')).toHaveText('ML-DSA-65 / X25519MLKEM768');
  await expect(cdf.getByRole('heading')).toBeInViewport();
  await expect.poll(async () => {
    const headingBox = await cdf.getByRole('heading').boundingBox();
    const navigationBox = await page.getByRole('navigation', { name: '实验工作区导航' }).boundingBox();
    return headingBox.y >= navigationBox.y + navigationBox.height;
  }).toBe(true);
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
    if (!await page.getByTestId('financial-business-settings').count()) {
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
    } else { await page.goto(origin+'/pqc/benchmark?step=tls'); }
    await expect(page).toHaveURL(/\/pqc\/benchmark(?:\?step=tls)?$/);
    await expect(page.getByTestId('pqc-signature-cards')).toBeVisible();
    await expect(page.getByTestId('pqc-signature-cards').locator('.family-toggle').filter({ hasText: 'ML-DSA' })).toBeVisible();
    await expect(page.getByRole('button', { name: '移除 ML-DSA-65', exact: true })).toBeVisible();
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    await noOverflow();
    await page.setViewportSize({ width: 1440, height: 900 });
    await shot('settings-desktop');
    const referencePage = await context.newPage();
    await referencePage.setViewportSize(page.viewportSize());
    await referencePage.goto(origin + '/@fs/' + path.join(fixture, 'reference.html'));
    await referencePage.screenshot({path:path.join(output,'reference-desktop.png'),animations:'disabled'});
    const measure=async target=>target.evaluate(()=>Object.fromEntries(['.sidebar','.topbar','.page','.business-context','.protocol-panel','.algorithm-grid','.summary-column'].map(selector=>{const element=document.querySelector('.tls-design '+selector)??document.querySelector(selector);const rect=element.getBoundingClientRect(),style=getComputedStyle(element);return [selector,{x:rect.x,y:rect.y,width:rect.width,padding:style.padding,background:style.backgroundColor,color:style.color}]})));
    const geometry={reference:await measure(referencePage),implementation:await measure(page)};
    for(const selector of ['.sidebar','.topbar','.page','.business-context','.protocol-panel','.algorithm-grid','.summary-column']){for(const axis of ['x','y','width'])assert.ok(Math.abs(geometry.reference[selector][axis]-geometry.implementation[selector][axis])<=1,selector+' '+axis); for(const property of ['padding','background','color'])assert.equal(geometry.reference[selector][property],geometry.implementation[selector][property],selector+' '+property);}
    await writeFile(path.join(output,'reference-geometry.json'),JSON.stringify(geometry,null,2));
    await referencePage.close();
    const signaturePanel = page.getByTestId('pqc-signature-cards');
    const kemPanel = page.getByTestId('pqc-kem-menu');
    const sigBox = await signaturePanel.boundingBox();
    const kemBox = await kemPanel.boundingBox();
    assert.equal(Math.round(sigBox.y), Math.round(kemBox.y));
    // A family button only expands; it never changes the selected count.
    await signaturePanel.locator('.family-toggle').first().click();
    await expect(page.getByRole('button', { name: '移除 ML-DSA-65', exact: true })).toBeVisible();
    await signaturePanel.locator('.family-toggle').first().click();
    await page.getByRole('radio', { name: '纯 PQC TLS' }).check();
    await signaturePanel.getByRole('checkbox', { name: 'ML-DSA-44', exact: false }).check();
    await kemPanel.getByRole('checkbox', { name: 'ML-KEM-512', exact: false }).check();
    await page.getByRole('checkbox', { name: '附加延迟 20 ms', exact: false }).check();
    await expect(page.getByTestId('pqc-experiment-summary')).toContainText('40');
    await page.getByRole('button', { name: '查看全部组合' }).click();
    await expect(page.locator('.tls-combination-table tbody tr')).toHaveCount(8);
    await expect(page.locator('.n-drawer-content')).toContainText('8 个候选组合');
    await shot('combinations-desktop');
    await page.keyboard.press('Escape');
    await expect(page.getByRole('button', { name: '查看全部组合' })).toBeFocused();
    await page.getByRole('radio', { name: '混合 TLS' }).check();
    await expect(page.getByTestId('pqc-experiment-start')).toBeDisabled();
    await expect(kemPanel.getByRole('checkbox', { name: 'ML-KEM-512', exact: false })).toBeChecked();
    await shot('settings-incompatible');
    await kemPanel.getByRole('checkbox', { name: 'ML-KEM-512', exact: false }).uncheck();
    await signaturePanel.getByRole('checkbox', { name: 'ML-DSA-44', exact: false }).uncheck();
    await page.getByRole('checkbox', { name: '附加延迟 20 ms', exact: false }).uncheck();
    await page.evaluate(() => { window.__reviewOptionsFailure = true; });
    await page.getByRole('button', { name: /刷新\s*目录/ }).click();
    await expect(page.getByTestId('pqc-experiment-start')).toBeDisabled();
    await expect(page.locator('.tls-catalog-alert')).toContainText('上次目录');
    await expect(page.getByRole('button', { name: '移除 ML-DSA-65', exact: true })).toBeVisible();
    await shot('settings-refresh-error');
    await page.evaluate(() => { window.__reviewOptionsFailure = false; });
    await page.getByRole('button', { name: '重新读取', exact: true }).click();
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    // Review a larger candidate set without ever creating an experiment.
    const savedDraft = await page.evaluate(() => localStorage.getItem('ngcc-benchmark-bench-1-draft'));
    await page.getByRole('radio', { name: '纯 PQC TLS' }).check();
    await signaturePanel.getByRole('button', { name: /全选当前结果/ }).click();
    await kemPanel.getByRole('checkbox', { name: 'ML-KEM-512', exact: false }).check();
    await page.getByRole('checkbox', { name: '附加延迟 20 ms', exact: false }).check();
    await page.getByRole('checkbox', { name: '受限网络', exact: false }).check();
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    await expect(page.getByTestId('pqc-experiment-summary')).toContainText('可选择重试');
    await page.getByRole('button', { name: '查看全部组合' }).click();
    await expect(page.locator('.tls-combination-table tbody tr')).toHaveCount(12);
    await page.getByRole('button', { name: '下一页', exact: true }).click();
    await expect(page.locator('.tls-combination-table tbody tr').first().locator('td').first()).toHaveText('13');
    await shot('combinations-paginated');
    await page.keyboard.press('Escape');
    await page.evaluate(draft => { localStorage.setItem('ngcc-benchmark-bench-1-draft', draft); }, savedDraft);
    await page.reload();
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    for (const [width, height] of [[1280, 800], [1024, 800]]) {
      await page.setViewportSize({ width, height });
      // Reserve the existing application's expanded-sidebar footprint.
      // The TLS workspace now renders the actual reference sidebar.
      await expect(page.locator('.benchmark-settings-v2')).not.toHaveClass(/tls-wide/);
      await noOverflow();
      await shot(`settings-${width}-sidebar`);
    }

    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();
    await expect(page.getByTestId('pqc-experiment-start')).toHaveCount(1);
    await expect(page.locator('.tls-mobile-count')).toContainText('5 次 TLS 调用');
    await noOverflow();
    await shot('settings-mobile');
    await page.getByRole('button', { name: '查看全部组合' }).click();
    await expect(page.locator('.tls-combination-table tbody tr')).toHaveCount(1);
    await noOverflow();
    await shot('combinations-mobile');
    await page.keyboard.press('Escape');
    const settingsCalls = await page.evaluate(() => window.__reviewCalls);
    assert.equal(settingsCalls.filter(call => call.url.endsWith('/preview')).length, 0);
    assert.equal(settingsCalls.filter(call => call.method === 'post' && call.url.endsWith('/experiments')).length, 0);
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
    await page.goto(`${origin}/pqc/benchmark?step=tls&dark=1`);
    await expect(page.getByTestId('pqc-experiment-start')).toBeEnabled();
    await noOverflow();
    await shot('settings-dark-mobile');
    await page.setViewportSize({ width: 1440, height: 900 });
    await shot('settings-dark-desktop');
  }
  assert.equal(errors.length, 0, errors.join('\n'));
  const result = { passed: true, viewports: [1440, 1280, 1024, 390], real_routes: true, synthetic_data: true, simulated_creates: tlsOnly ? 0 : 1, live_api_calls: 0, console_errors: errors };
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result));
} finally {
  await browser?.close();
  await server.close();
}
