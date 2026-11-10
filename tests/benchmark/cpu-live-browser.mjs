/** Verify newly created real CPU experiment groups in the published application. */
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { normalizeControl } from '../../web/src/service/pqc/generated/boundary.ts';
import { stageNetworkLabel } from '../../web/src/service/pqc/stage-analysis.ts';
const root = fileURLToPath(new URL('../../', import.meta.url));
const require = createRequire(path.join(root, 'web/package.json'));
const binding = JSON.parse(await readFile(path.join(root, (process.platform === 'darwin' ? '.runtime/macos/repo_binding.local.json' : '.plan/repo_binding.local.json')), 'utf8'));
const stage = path.join(binding.runtime_data_root, 'framework/p08-stage');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= process.platform === 'darwin' ? path.join(root, '.runtime/macos/browsers') : path.join(stage, 'browsers');
const { chromium, expect } = require('@playwright/test');
const live = JSON.parse(await readFile(path.join(root, '.runtime/results-cpu-live.json'), 'utf8'));
if (!live.passed && process.env.PQC_CPU_ALLOW_PARTIAL !== '1') throw new Error('Real API CPU validation must finish first');
const actor = JSON.parse(await readFile(path.join(binding.runtime_data_root, (process.platform === 'darwin' ? 'portable/login.json' : 'tls-payments/application-p10-main/actor.json')), 'utf8'));
const output = path.join(root, process.env.PQC_CPU_BROWSER_OUTPUT ?? '.runtime/results-cpu-live-browser');
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: path.join(stage, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(stage, 'browser-fonts/fonts.conf') } });
const errors = [];
const verified = [];
async function hoverStageTooltip(page, chart) {
  await chart.scrollIntoViewIfNeeded();
  const box = await chart.boundingBox();
  await page.mouse.move(box.x + box.width / 2 + 19, box.y + box.height / 2);
  const tooltip = chart.getByText(/^(CPU 耗时|阶段耗时) · P(50|95)$/).locator('..');
  await expect(tooltip).toBeVisible();
  return tooltip;
}
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 1000 }, locale: 'zh-CN' });
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('http://127.0.0.1:19528/login');
  const form = page.locator('form').first();
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await expect(page).not.toHaveURL(/\/login/, { timeout: 30000 });
  for (const group of live.results) {
    const detailReply = page.waitForResponse(response => new URL(response.url()).pathname === `/api/pqc/v1/bench/experiments/${group.group_id}`);
    await page.goto(`http://127.0.0.1:19528/pqc/dashboard/cockpit?group_id=${group.group_id}`);
    const response = await detailReply;
    const detail = normalizeControl(response.status(), await response.json());
    await expect(page.getByTestId('pqc-experiment-progress')).toHaveCount(0);
    const summary = page.getByTestId('pqc-result-summary');
    await expect(summary).toHaveCount(1);
    const summaryValues = summary.locator('dd');
    await expect(summaryValues.nth(0)).toHaveText(String(detail.cases.length));
    await expect(summaryValues.nth(1)).toHaveText(`${detail.summary.success} / ${detail.summary.planned_repeats}`);
    await expect(summaryValues.nth(2)).toHaveText(`${detail.summary.failed} / ${detail.summary.timeout}`);
    await expect(summaryValues.nth(3)).toHaveText(String(detail.summary.confirmed_count));
    if (!await summary.evaluate(el => el.parentElement.firstElementChild === el)) throw new Error('Completed summary must replace progress above results');
    await expect(page.getByTestId('pqc-benchmark-comparison')).toBeVisible({ timeout: 30000 });
    await page.locator('.n-tabs-tab').filter({ hasText: '阶段分析' }).click();
    const stages = page.getByRole('region', { name: '阶段分析', exact: true });
    await expect(stages).not.toContainText(/namespaces|loopback-v1/i);
    await expect(stages.locator('.network-select')).toContainText('本地网络');
    await expect(stages.locator('.case-select')).not.toContainText('本地网络');
    await expect(stages.locator('.stage-column-chart canvas')).toHaveCount(3);
    await expect(stages.locator('.empty-chart:visible')).toHaveCount(0);
    await expect(stages.locator('.stage-table tbody tr')).toHaveCount(1);
    await expect(stages.locator('.stage-table')).not.toContainText('未采集');
    if (group.mode === 'hybrid') await expect(stages).toContainText('PQC + 经典');
    const metricKeys = Object.keys(group.metrics);
    const checkedNetworks = [];
    const checkedTooltips = [];
    for (const network of group.network_profiles) {
      const currentCase = detail.cases.find(item => item.network_profile_id === network);
      if (network !== 'local') {
        await stages.locator('.network-select').click();
        await page.locator('.n-base-select-option').filter({ hasText: stageNetworkLabel(currentCase) }).click();
      }
      await expect(stages.locator('.stage-table')).not.toContainText('未采集');
      for (const [percentileIndex, percentile] of ['p50', 'p95', 'p50'].entries()) {
        await stages.getByText(percentile.toUpperCase(), { exact: true }).click();
        await expect.poll(async () => {
          const cells = await stages.locator('.stage-table tbody tr').first().locator('td').allTextContents();
          return Math.max(...metricKeys.map((key, index) => Math.abs(Number(cells[index + 1].replaceAll(',', '').trim()) - Number(currentCase.summary.metrics[key][percentile]) / 1000)));
        }).toBeLessThanOrEqual(0.00051);
        if (network === 'local' && percentileIndex < 2) {
          for (let chartIndex = 0; chartIndex < 3; chartIndex++) {
            const tooltip = await hoverStageTooltip(page, stages.locator('.stage-column-chart').nth(chartIndex));
            await expect(tooltip).toContainText((chartIndex < 2 ? 'CPU 耗时' : '阶段耗时') + ' · ' + percentile.toUpperCase());
            await expect(tooltip).toContainText('有效采样：2 次');
            await expect(tooltip).toContainText(/µs|ms/);
            await expect(tooltip).not.toContainText(/至少|采样提示|计时范围|微秒|毫秒|结果可能波动/);
            await expect(tooltip).not.toContainText(/evp_operation_boundary|eal_operation_boundary|CLOCK_THREAD_CPUTIME_ID|\bn=|小样本|\bclient\b|\bserver\b/);
            checkedTooltips.push({ chart: chartIndex, percentile, text: await tooltip.textContent() });
            if (!verified.length && chartIndex === 0) await tooltip.screenshot({ path: path.join(output, `tooltip-${percentile}-1366.png`) });
          }
          await page.mouse.move(0, 0);
        }
      }
      checkedNetworks.push({ network, percentiles: ['p50', 'p95'], metrics: metricKeys });
    }
    if (group.network_profiles.length > 1) {
      const localCase = detail.cases.find(item => item.network_profile_id === 'local');
      await stages.locator('.network-select').click();
      await page.locator('.n-base-select-option').filter({ hasText: stageNetworkLabel(localCase) }).click();
      await expect(stages.locator('.stage-table tbody tr')).toHaveCount(1);
      await expect.poll(async () => {
        const cell = await stages.locator('.stage-table tbody tr td').nth(1).textContent();
        return Math.abs(Number(cell.replaceAll(',', '').trim()) - Number(localCase.summary.metrics[metricKeys[0]].p50) / 1000);
      }).toBeLessThanOrEqual(0.00051);
    }
    const values = await stages.locator('.stage-table tbody tr').first().locator('td').allTextContents();
    for (const value of values.slice(1, 6)) if (!(Number(value.replaceAll(',', '').trim()) > 0)) throw new Error('CPU cell is missing: ' + value);
    for (const width of [1366, 375]) {
      await page.setViewportSize({ width, height: 1000 });
      await expect.poll(() => page.locator('.tls-design').evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
      await page.evaluate(() => { const el = document.querySelector('.tls-design'); el.scrollTop = 0; el.style.position = 'relative'; el.style.overflow = 'visible'; window.scrollTo(0, 0); });
      await page.screenshot({ path: path.join(output, `${group.backend}-${group.mode}-${group.group_id.slice(0, 8)}-${width}.png`), fullPage: true, animations: 'disabled' });
      await page.evaluate(() => { const el = document.querySelector('.tls-design'); el.style.removeProperty('position'); el.style.removeProperty('overflow'); });
      if (!verified.length && width === 375) {
        const tooltip = await hoverStageTooltip(page, stages.locator('.stage-column-chart').first());
        const tooltipBox = await tooltip.boundingBox();
        if (tooltipBox.x < 0 || tooltipBox.x + tooltipBox.width > width) throw new Error('Tooltip exceeds the viewport');
        await tooltip.screenshot({ path: path.join(output, 'tooltip-p50-375.png') });
        await page.mouse.move(0, 0);
      }
    }
    verified.push({ group_id: group.group_id, backend: group.backend, mode: group.mode, cpu_cells: values.slice(1, 6), checked_networks: checkedNetworks, checked_tooltips: checkedTooltips });
  }
  if (errors.length) throw new Error(errors.join('\n'));
  await writeFile(path.join(output, 'result.json'), JSON.stringify({ passed: true, real_api: true, synthetic_render_data: false, stage_labels_without_topology: true, groups: verified, page_errors: errors }, null, 2) + '\n');
  console.log(JSON.stringify({ passed: true, real_groups: verified.length, screenshots: verified.length * 2, page_errors: errors }));
} finally { await browser.close(); }
