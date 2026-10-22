/** Real UI regression: independent menus, deferred checks and one synthetic experiment. */
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { normalizeControl } from '../../web/src/service/pqc/generated/boundary.ts';

const root = fileURLToPath(new URL('../../', import.meta.url));
const aigis = process.env.NGCC_UI_AIGIS === '1';
const signatureFamily = aigis ? 'Aigis-Sig+' : 'BiT';
const reportPrefix = process.env.NGCC_UI_REPORT_PREFIX || (aigis ? 'aigis' : 'reference');
if (!/^[a-z0-9-]+$/.test(reportPrefix)) throw new Error('Invalid UI report prefix');
const require = createRequire(new URL('../../web/package.json', import.meta.url));
const binding = JSON.parse(await readFile(path.join(root, '.plan/repo_binding.local.json'), 'utf8'));
const actor = JSON.parse(await readFile(path.join(binding.runtime_data_root, 'tls-payments/application-p10-main/actor.json'), 'utf8'));
const stage = path.join(binding.runtime_data_root, 'framework/p08-stage');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(stage, 'browsers');
const { chromium, expect } = require('@playwright/test');
const browser = await chromium.launch({
  headless: true,
  args: ['--no-proxy-server'],
  env: { ...process.env, LD_LIBRARY_PATH: path.join(stage, 'browser-libs/usr/lib/x86_64-linux-gnu'), FONTCONFIG_FILE: path.join(stage, 'browser-fonts/fonts.conf') }
});
let page;
try {
  page = await browser.newPage({ viewport: { width: 1366, height: 900 }, locale: 'zh-CN' });
  const failures = [];
  const calls = [];
  const progresses = [];
  const responseTasks = [];
  let latestDetail;
  let submissions = 0;
  page.on('pageerror', error => failures.push(error.message));
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname.includes('/bench/')) calls.push(url.pathname);
    if (url.pathname === '/api/pqc/v1/bench/experiments' && request.method() === 'POST') submissions += 1;
  });
  page.on('response', response => {
    if (/\/bench\/experiments\/[^/]+$/.test(new URL(response.url()).pathname)) {
      responseTasks.push(response.json().then(body => {
        const detail = normalizeControl(response.status(), body);
        latestDetail = detail;
        if (detail.progress) progresses.push(detail.progress);
      }).catch(error => failures.push(error.message)));
    }
  });
  await page.goto('http://127.0.0.1:19528/login?redirect=/pqc/benchmark');
  const form = page.locator('form').first();
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await expect(page.getByTestId('pqc-business-settings')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId('pqc-simulate')).toBeVisible();
  expect(calls).toEqual([]);

  // Enter TLS directly without confirming business settings.
  const catalogReply = page.waitForResponse(response => new URL(response.url()).pathname === '/api/pqc/v1/bench/options');
  await page.goto('http://127.0.0.1:19528/pqc/benchmark');
  const response = await catalogReply;
  const options = normalizeControl(response.status(), await response.json());
  await response.finished();
  const firstCatalogMs = response.request().timing().responseEnd;
  expect(options.validation).toBe('on_start');
  expect(options.signatures.filter(row => row.collection === 'NGCC')).toHaveLength(34);
  expect(options.key_establishments.filter(row => row.collection === 'NGCC')).toHaveLength(41);
  const selectedKem = options.key_establishments.find(row => row.collection === 'NGCC' && row.available && (!aigis || row.family === 'Aigis-Enc+'));
  const selectedSignature = options.signatures.find(row => row.collection === 'NGCC' && row.family === signatureFamily);
  expect(selectedKem).toBeTruthy();
  expect(selectedSignature.available).toBe(true);
  await expect(page.getByTestId('pqc-experiment-settings')).toBeVisible();
  const signatures = page.getByTestId('pqc-signature-cards');
  const kem = page.getByTestId('pqc-kem-menu');
  await expect(page.getByTestId('pqc-auth-menu')).toHaveCount(0);
  await expect(page.getByLabel('经典密钥交换')).toBeVisible();
  await signatures.getByRole('button', { name: '经典', exact: true }).click();
  await signatures.getByRole('button', { name: 'SM2', exact: true }).click();
  await expect(signatures).toContainText('RFC 8998');
  await page.getByRole('button', { name: /^纯 PQC TLS/ }).click();
  await expect(page.getByLabel('经典密钥交换')).toHaveCount(0);
  await expect(signatures.getByRole('button', { name: '经典', exact: true })).toHaveCount(0);
  await signatures.locator('.algorithm-selected button').click();
  await signatures.getByRole('button', { name: 'NGCC', exact: true }).click();
  await signatures.getByRole('searchbox').fill(signatureFamily);
  await signatures.getByRole('button', { name: signatureFamily, exact: true }).click();
  await kem.locator('.algorithm-selected button').click();
  await kem.getByRole('button', { name: 'NGCC', exact: true }).click();
  await kem.getByRole('searchbox').fill(selectedKem.family);
  await kem.getByRole('button', { name: selectedKem.family, exact: true }).click();
  await expect(signatures.getByRole('button', { name: '移除 ' + selectedSignature.label, exact: true })).toBeVisible();
  await page.getByLabel('最低 PQC 安全类别').selectOption('5');
  await expect(page.getByTestId('pqc-experiment-start')).toBeDisabled();
  await page.getByLabel('最低 PQC 安全类别').selectOption('0');
  await signatures.getByRole('searchbox').fill('');
  await kem.getByRole('searchbox').fill('');
  await expect(page.getByTestId('pqc-experiment-settings')).not.toContainText(/绑定已验证|来源未登记/);
  await page.screenshot({ path: path.join(root, `ngcc-pilot/reports/${reportPrefix}-menu-desktop.png`), fullPage: true, animations: 'disabled' });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.getByTestId('pqc-signature-cards').evaluate(node => {
    const box = node.getBoundingClientRect();
    const parameters = node.querySelector('.algorithm-parameters').getBoundingClientRect();
    return box.left >= 0 && box.left < 40 && box.right <= window.innerWidth && parameters.right <= box.right && document.documentElement.scrollWidth <= window.innerWidth;
  })).toBe(true);
  await page.screenshot({ path: path.join(root, `ngcc-pilot/reports/${reportPrefix}-menu-mobile.png`), fullPage: true, animations: 'disabled' });
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.getByRole('button', { name: '编辑业务设置', exact: true }).click();
  await expect(page.getByTestId('pqc-simulate')).toBeVisible();
  await page.getByText('1 次', { exact: true }).click();
  const generatedReply = page.waitForResponse(reply => new URL(reply.url()).pathname === '/api/pqc/v1/bench/datasets' && reply.request().method() === 'POST');
  await page.getByTestId('pqc-simulate').click();
  const generatedResponse = await generatedReply;
  const generated = normalizeControl(generatedResponse.status(), await generatedResponse.json());
  expect(generated.item_count).toBe(100);
  await expect(page.getByTestId('pqc-simulate')).toBeEnabled();
  await page.getByTestId('pqc-business-next').click();
  await expect(signatures.getByRole('button', { name: '移除 ' + selectedSignature.label, exact: true })).toBeVisible();
  expect(calls.filter(url => url.endsWith('/preview'))).toHaveLength(0);
  expect(submissions).toBe(0);

  const started = Date.now();
  const submittedReply = page.waitForResponse(reply => new URL(reply.url()).pathname === '/api/pqc/v1/bench/experiments' && reply.request().method() === 'POST');
  await page.getByTestId('pqc-experiment-start').click();
  const submittedResponse = await submittedReply;
  const accepted = normalizeControl(submittedResponse.status(), await submittedResponse.json());
  const submissionMs = Date.now() - started;
  console.log(JSON.stringify({ stage: 'submitted', group_id: accepted.group_id, submission_ms: submissionMs }));
  await expect(page.getByTestId('pqc-experiment-progress')).toBeVisible({ timeout: 15_000 });
  await expect(page.getByTestId('pqc-experiment-progress').getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100', { timeout: 180_000 });
  await Promise.all(responseTasks);
  expect(progresses.some(item => item.percent < 100)).toBe(true);
  expect(progresses.at(-1).completed_repeats).toBe(1);
  expect(latestDetail.status).toBe('completed');
  expect(latestDetail.summary.confirmed_count).toBe(100);
  expect(latestDetail.config.method).toBe('tls-curl-v1');
  expect(latestDetail.config.draft.spec_version).toBe('bench-3');
  expect(latestDetail.config.draft.tls_mode).toBe('pure_pqc');
  expect(latestDetail.config.draft.classical_group).toBeNull();
  expect(latestDetail.cases[0].tls_profile.certificate.pqc_ca).toBe(true);
  expect(latestDetail.config.draft.message_signatures).toBeUndefined();
  expect(latestDetail.cases[0].signature).toBeUndefined();
  expect(latestDetail.cases[0].tls_authentication_id).toBe(selectedSignature.id);
  expect(latestDetail.cases[0].key_establishment_id).toBe(selectedKem.id);
  expect(latestDetail.summary.metrics.sign_compute_ns).toBeUndefined();
  expect(latestDetail.summary.metrics.verify_compute_ns).toBeUndefined();
  expect(progresses.some(item => item.phase === 'signing' || item.phase === 'keygen')).toBe(false);
  await expect(page.locator('body')).not.toContainText(/response object has an invalid member name|timeout of \d+ms/);
  expect(failures).toEqual([]);
  expect(submissions).toBe(1);
  const report = { status: 'pass', method: latestDetail.config.method, business_message_signature: false, tls_signature: latestDetail.cases[0].tls_authentication_id, real_login: true, menu_response_ms: Math.round(firstCatalogMs), submission_ms: submissionMs, independent_selection: true, business_requires_no_catalog: true, preview_requests_before_start: 0, simulation_button_first_render: true, generated_synthetic_items: 100, group_id: accepted.group_id, confirmed_count: latestDetail.summary.confirmed_count, final_status: latestDetail.status, progress_observations: progresses, page_errors: failures, created_experiments: submissions };
  report.tls_kem = latestDetail.cases[0].key_establishment_id;
  report.tls_mode = latestDetail.config.draft.tls_mode;
  report.pqc_ca = latestDetail.cases[0].tls_profile.certificate.pqc_ca;
  report.validation_report_sha256 = createHash('sha256').update(await readFile(path.join(root, '.runtime/tls-reference/validation-report.json'))).digest('hex');
  await writeFile(path.join(root, `ngcc-pilot/reports/${reportPrefix}-ui-regression.json`), JSON.stringify(report, null, 2) + '\n');
  console.log(JSON.stringify(report));
} catch (error) {
  if (page) {
    await page.screenshot({ path: path.join(root, '.runtime/ngcc/ui-regression-failure.png'), fullPage: true });
    console.log(JSON.stringify({ page_url: page.url(), rendered_sections: await page.locator('[data-testid]').evaluateAll(nodes => nodes.map(node => node.getAttribute('data-testid'))) }));
  }
  throw error;
} finally {
  await browser.close();
}
