#!/usr/bin/env node
/**
 * Real-browser P08 driver. It uses the normal login form and real proxied
 * control API. It deliberately has no route interception, storage-state dump,
 * trace, video, request-body capture, or API shortcut.
 *
 * Root copies this file and the authoritative generated boundary.ts into
 * WEB/.pqc-tooling/browser/ before invoking it with the private gate inputs.
 */
import { chromium } from '@playwright/test';
import { mkdir, readFile, writeFile, chmod, lstat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { normalizeControl } from './boundary.ts';

const require = createRequire(import.meta.url);
const ORIGIN = 'http://127.0.0.1:20527';
const API_PREFIX = '/api/v1/business/pqc/v1';
const GATE = process.env.PQFIN_P08_GATE;
const OUTPUT = process.env.PQFIN_P08_OUTPUT;
const CREDENTIALS = process.env.PQFIN_P08_CREDENTIALS;
const ALLOWED_GATES = new Set(['fixed', 'P08-G01', 'P08-G02', 'P08-G03', 'P08-G05', 'P08-G06']);
const VIEWPORTS = [{ width: 1440, height: 900 }, { width: 1280, height: 720 }];
const TERMINAL_WORKBENCH = new Map([
  ['已完成', 'COMPLETED'],
  ['存在验签拒绝', 'COMPLETED_WITH_REJECTIONS'],
  ['运行失败', 'FAILED'],
  ['已取消', 'CANCELLED'],
  ['结果待确认', 'RECOVERY_REQUIRED']
]);
const ACTIVE_WORKBENCH = new Set(['排队中', '预检中', '准备中', '运行中', '整理结果中']);

const outcome = {
  schema: 'P08_BROWSER_OBSERVATION_1',
  gate: GATE ?? null,
  status: 'NOT_STARTED',
  formal_pass: false,
  assertions: [],
  run_ids: [],
  dataset_ids: [],
  screenshots: [],
  request_counts: {},
  max_outstanding_by_interface: {},
  errors: [],
  notes: [
    'Observed through the normal authenticated browser session.',
    'No request bodies, credentials, storage state, trace, or video are retained.',
    'This browser output is evidence input; root owns formal gate evaluation.'
  ],
  required_external_evidence: []
};

const pendingRequests = new Map();
const activeRequests = new Map();
const errorDedup = new Set();
const responseObservations = [];
let capabilityPayload = null;
let capabilityResolve;
let capabilityReject;
let activePage = null;
const capabilityReady = new Promise((resolve, reject) => {
  capabilityResolve = resolve;
  capabilityReject = reject;
});
// Preserve rejection for the explicit capability await while preventing a
// teardown-time response failure from terminating Node before its report.
void capabilityReady.catch(() => {});
let credentials = null;
let ownedBrowser = null;
process.once('SIGTERM', () => {
  void (async () => {
    try { await ownedBrowser?.close(); }
    finally { process.exit(143); }
  })();
});

function assertGate(ok, name, detail = '') {
  outcome.assertions.push({ name, passed: Boolean(ok), ...(detail ? { detail } : {}) });
  if (!ok) throw new Error(`browser assertion failed: ${name}`);
}

function sanitizedError(value) {
  let text = typeof value === 'string' ? value : value?.message ?? String(value);
  for (const secret of [credentials?.user_name, credentials?.password]) {
    if (typeof secret === 'string' && secret.length > 0) text = text.split(secret).join('[REDACTED]');
  }
  return text
    .replace(/Bearer\s+[^\s,;]+/gi, 'Bearer [REDACTED]')
    .replace(/https?:\/\/[^\s)]+/gi, match => {
      try {
        const url = new URL(match);
        return `${url.origin}${url.pathname}`;
      } catch {
        return '[URL]';
      }
    })
    .replace(/[A-Za-z0-9_+/=-]{160,}/g, '[REDACTED_LONG_VALUE]')
    .slice(0, 500);
}

function safePath(request) {
  try {
    const pathname = new URL(request.url()).pathname;
    if (pathname === '/proxy-default') return '/api/v1';
    if (pathname.startsWith('/proxy-default/')) return `/api/v1${pathname.slice('/proxy-default'.length)}`;
    return pathname;
  } catch {
    return '/[invalid-url]';
  }
}

function updateRequestCount(key) {
  outcome.request_counts[key] = (outcome.request_counts[key] ?? 0) + 1;
}

function finishRequest(request) {
  const key = activeRequests.get(request);
  if (!key) return;
  activeRequests.delete(request);
  const next = Math.max(0, (pendingRequests.get(key) ?? 1) - 1);
  pendingRequests.set(key, next);
}

function capturePage(page) {
  page.on('request', request => {
    const pathname = safePath(request);
    if (!pathname.startsWith(API_PREFIX)) return;
    const key = `${request.method().toUpperCase()} ${pathname}`;
    updateRequestCount(key);
    activeRequests.set(request, key);
    const next = (pendingRequests.get(key) ?? 0) + 1;
    pendingRequests.set(key, next);
    outcome.max_outstanding_by_interface[key] = Math.max(outcome.max_outstanding_by_interface[key] ?? 0, next);
  });
  page.on('requestfinished', finishRequest);
  page.on('requestfailed', request => {
    finishRequest(request);
    const pathname = safePath(request);
    const failure = request.failure()?.errorText ?? '';
    if (pathname.startsWith(API_PREFIX) && failure !== 'net::ERR_ABORTED') {
      const kind = `requestfailed:${request.method().toUpperCase()} ${pathname}`;
      if (!errorDedup.has(kind)) {
        errorDedup.add(kind);
        outcome.errors.push({ kind, message: 'PQC control request failed; response details omitted' });
      }
    }
  });
  page.on('console', message => {
    if (message.type() !== 'error') return;
    const kind = `console:${message.type()}:${sanitizedError(message.text())}`;
    if (errorDedup.has(kind)) return;
    errorDedup.add(kind);
    outcome.errors.push({ kind: 'console.error', message: sanitizedError(message.text()) });
  });
  page.on('pageerror', error => {
    const kind = `pageerror:${error.name}`;
    if (errorDedup.has(kind)) return;
    errorDedup.add(kind);
    outcome.errors.push({ kind: 'pageerror', message: sanitizedError(error) });
  });
  page.on('response', response => {
    const pathname = safePath(response.request());
    if (pathname.startsWith(API_PREFIX)) {
      const httpStatus = response.status();
      responseObservations.push(response.json().then(envelope => {
        const code = typeof envelope?.code === 'string' && /^\d{4}$/.test(envelope.code) ? envelope.code : '[invalid]';
        if (httpStatus < 200 || httpStatus >= 300 || code !== '0000') {
          outcome.errors.push({ kind: 'control.response', message: `${response.request().method()} ${pathname} HTTP ${httpStatus} code ${code}` });
        }
      }).catch(() => {
        outcome.errors.push({ kind: 'control.response', message: `${response.request().method()} ${pathname} HTTP ${httpStatus} invalid JSON envelope` });
      }));
    }
    if (safePath(response.request()) !== `${API_PREFIX}/capabilities` || response.status() < 200 || response.status() >= 300) return;
    void response.json().then(value => {
      const payload = normalizeControl(response.status(), value);
      if (!payload || !Array.isArray(payload.algorithms) || !Array.isArray(payload.tls_profiles)) return;
      capabilityPayload = payload;
      capabilityResolve(payload);
    }).catch(() => {
      capabilityReject(new Error('Could not read the real public capabilities response'));
    });
  });
}

async function readCredentials() {
  if (!CREDENTIALS || !path.isAbsolute(CREDENTIALS)) throw new Error('private actor credential path is required');
  let info;
  try {
    info = await lstat(CREDENTIALS);
  } catch {
    throw new Error('private actor credential file is unavailable');
  }
  if (!info.isFile() || info.isSymbolicLink() || info.nlink !== 1 || (info.mode & 0o777) !== 0o600 ||
      (typeof process.getuid === 'function' && info.uid !== process.getuid())) {
    throw new Error('private actor credential file identity or permissions are refused');
  }
  let parsed;
  try {
    parsed = JSON.parse(await readFile(CREDENTIALS, 'utf8'));
  } catch {
    throw new Error('private actor credentials could not be read');
  }
  if (!Number.isSafeInteger(parsed?.user_id) || typeof parsed?.user_name !== 'string' ||
      typeof parsed?.password !== 'string' || !parsed.user_name || !parsed.password) {
    throw new Error('private actor credential file has an invalid shape');
  }
  return { user_id: parsed.user_id, user_name: parsed.user_name, password: parsed.password };
}

async function realLogin(page) {
  await page.goto(`${ORIGIN}/login?redirect=/pqc/payment/workbench`, { waitUntil: 'domcontentloaded' });
  const form = page.locator('form').first();
  await form.waitFor({ state: 'visible' });
  const userInput = form.locator('input:not([type="password"])').first();
  // The form's first non-password input is the actual username field.
  await userInput.fill(credentials.user_name);
  await form.locator('input[type="password"]').fill(credentials.password);
  const submit = form.getByRole('button', { name: /确认|确定/ }).first();
  await submit.click();
  await page.waitForURL(url => url.pathname !== '/login', { timeout: 30_000 });
  await page.waitForLoadState('domcontentloaded');
  assertGate(new URL(page.url()).pathname !== '/login', 'real_login_form_completed');
}

async function openMenuPage(page, label, testId) {
  const menuLabel = page.getByText(label, { exact: true }).first();
  if (!(await menuLabel.isVisible())) {
    const parent = page.getByText('模拟付款实验', { exact: true }).first();
    if (await parent.isVisible()) await parent.click();
  }
  await menuLabel.waitFor({ state: 'visible', timeout: 20_000 });
  await menuLabel.click();
  await page.getByTestId(testId).waitFor({ state: 'visible', timeout: 20_000 });
  if (testId.startsWith('pqc-')) await waitCapabilities();
  return new URL(page.url()).pathname;
}

async function waitCapabilities(timeoutMs = 30_000) {
  if (capabilityPayload) return capabilityPayload;
  let timeout;
  try {
    return await Promise.race([
      capabilityReady,
      new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error('real capabilities response timed out')), timeoutMs); })
    ]);
  } finally {
    clearTimeout(timeout);
  }
}

async function capturePqcScreenshot(page, filename) {
  const userLabel = credentials?.user_name
    ? page.getByText(credentials.user_name, { exact: true })
    : page.locator('.__no-user-label__');
  const destination = path.join(OUTPUT, filename);
  await page.screenshot({ path: destination, fullPage: false, animations: 'disabled', mask: [page.locator('input'), userLabel] });
  outcome.screenshots.push(filename);
}

async function captureFailureContext(page) {
  let safeUrl = null;
  let pathname = null;
  let publicMenuText = [];
  let screenshot = null;
  try {
    const current = new URL(page.url());
    pathname = sanitizedError(current.pathname);
    safeUrl = sanitizedError(`${current.origin}${current.pathname}`);
  } catch {
    pathname = '[unavailable]';
    safeUrl = '[unavailable]';
  }
  try {
    publicMenuText = await page.locator('.n-menu-item-content').evaluateAll(nodes => nodes
      .filter(node => {
        const rect = node.getBoundingClientRect();
        const style = getComputedStyle(node);
        return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
      })
      .map(node => node.textContent?.replace(/\s+/g, ' ').trim() ?? '')
      .filter(Boolean)
      .slice(0, 40));
    publicMenuText = publicMenuText.map(text => sanitizedError(text));
  } catch {
    publicMenuText = [];
  }
  if (!page.isClosed()) {
    try {
      const filename = 'failure-page.png';
      await page.screenshot({
        path: path.join(OUTPUT, filename),
        fullPage: false,
        animations: 'disabled',
        mask: [page.locator('input'), ...(credentials?.user_name ? [page.getByText(credentials.user_name, { exact: true })] : [])]
      });
      outcome.screenshots.push(filename);
      screenshot = filename;
    } catch {
      screenshot = 'unavailable';
    }
  } else {
    screenshot = 'page-already-closed';
  }
  outcome.failure_context = { url: safeUrl, pathname, public_menu_text: publicMenuText, screenshot };
}

async function visibleTestIds(page, ids) {
  for (const id of ids) {
    assertGate(await page.getByTestId(id).isVisible(), `visible:${id}`);
  }
}

async function waitButtonEnabled(page, testId, timeoutMs = 30_000) {
  await page.waitForFunction(id => {
    const element = document.querySelector(`[data-testid="${id}"]`);
    return element instanceof HTMLButtonElement && !element.disabled;
  }, testId, { timeout: timeoutMs });
}

async function waitSelectEnabled(page, testId, timeoutMs = 30_000) {
  await page.waitForFunction(id => {
    const element = document.querySelector(`[data-testid="${id}"]`);
    if (!element) return false;
    const disabledSelector = '[aria-disabled="true"],.n-base-selection--disabled,:disabled';
    return !element.matches(disabledSelector) && !element.querySelector(disabledSelector);
  }, testId, { timeout: timeoutMs });
}

async function layoutFacts(page, rootTestId) {
  return page.evaluate(rootId => {
    const root = document.querySelector(`[data-testid="${rootId}"]`);
    const rowCount = document.querySelectorAll('[data-testid="pqc-payment-pagination-50"] .n-data-table-tbody tr').length;
    const elements = [...document.querySelectorAll('[data-testid]')]
      .filter(element => {
        const rect = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        return rect.width > 0 && rect.height > 0 && style.visibility !== 'hidden' && style.display !== 'none';
      });
    const overlaps = [];
    for (let leftIndex = 0; leftIndex < elements.length; leftIndex += 1) {
      for (let rightIndex = leftIndex + 1; rightIndex < elements.length; rightIndex += 1) {
        const left = elements[leftIndex];
        const right = elements[rightIndex];
        if (left.contains(right) || right.contains(left)) continue;
        const a = left.getBoundingClientRect();
        const b = right.getBoundingClientRect();
        const area = Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left))
          * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));
        const threshold = Math.max(48, Math.min(a.width * a.height, b.width * b.height) * 0.04);
        if (area > threshold) overlaps.push([left.getAttribute('data-testid'), right.getAttribute('data-testid')]);
      }
    }
    return {
      viewport_width: window.innerWidth,
      document_scroll_width: document.documentElement.scrollWidth,
      root_scroll_width: root?.scrollWidth ?? null,
      root_client_width: root?.clientWidth ?? null,
      table_rows: rowCount,
      serious_testid_overlaps: overlaps.slice(0, 20)
    };
  }, rootTestId);
}

function signatureRows() {
  if (!capabilityPayload) throw new Error('real capabilities have not been observed');
  return capabilityPayload.algorithms.filter(entry => entry?.manifest?.kind === 'signature'
    && entry.manifest.algorithm_id === entry.capability?.algorithm_id
    && entry.manifest.parameter_set_id === entry.capability?.parameter_set_id
    && entry.manifest.implementation_id === entry.capability?.implementation_id);
}

function capabilityTriple(entry) {
  const manifest = entry.manifest;
  const capability = entry.capability;
  return {
    algorithm_id: capability.algorithm_id,
    parameter_set_id: capability.parameter_set_id,
    implementation_id: capability.implementation_id,
    option_prefix: `${manifest.algorithm_id} / ${manifest.parameter_set_id} / ${manifest.implementation_id}`,
    available: capability.available,
    reason_code: capability.reason_code ?? null
  };
}

function pickAvailableSignature(classification) {
  const available = signatureRows().filter(entry => entry.capability?.available === true);
  const isClassical = entry => ['ecdsa', 'rsa', 'ed25519', 'ed448'].includes(String(entry.manifest.algorithm_id).toLowerCase());
  const isPqc = entry => ['ml-dsa', 'falcon', 'sphincs+', 'slh-dsa', 'aigis-sig'].some(token =>
    String(entry.manifest.algorithm_id).toLowerCase().includes(token));
  const row = available.find(classification === 'classical' ? isClassical : isPqc);
  if (!row) throw new Error(`no currently available ${classification} signature was returned by the real registry`);
  return capabilityTriple(row);
}

function pickUnbuiltSignature() {
  const row = signatureRows().find(entry => entry.manifest.algorithm_id === 'aigis-sig-p08-unbuilt-fixture' &&
    entry.capability?.available === false &&
    entry.capability?.declared === true && entry.capability?.built === false && entry.capability?.reason_code === 'NATIVE_UNAVAILABLE');
  if (!row) throw new Error('the actual registry response has no declared unbuilt signature with reason NATIVE_UNAVAILABLE');
  return capabilityTriple(row);
}

function hasExactActualGroup(text, expectedGroup) {
  const groups = text.match(/\bX25519(?:MLKEM768)?\b/g) ?? [];
  return groups.includes(expectedGroup);
}

function readSeed() {
  const raw = process.env.PQFIN_P08_SEED;
  if (typeof raw !== 'string' || !/^(0|[1-9][0-9]*)$/.test(raw)) {
    throw new Error('PQFIN_P08_SEED must be provided as a fixed uint32 decimal');
  }
  const seed = Number(raw);
  if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) {
    throw new Error('PQFIN_P08_SEED must be a fixed uint32 decimal');
  }
  return seed;
}

async function selectVisibleOption(page, testId, accessibleName) {
  await waitSelectEnabled(page, testId);
  await page.getByTestId(testId).click();
  const option = page.locator('.n-base-select-menu:visible .n-base-select-option')
    .filter({ has: page.getByText(accessibleName, { exact: true }) });
  await option.waitFor({ state: 'visible' });
  await option.click();
}

async function matchingCapabilityOption(page, testId, triple) {
  // The locked Naive UI SelectOption renders divs without role="option".
  const options = page.locator('.n-base-select-menu:visible .n-base-select-option');
  const expectedStatus = triple.available
    ? '· 可用'
    : `· 不可用 · 原因：${triple.reason_code ?? '未提供原因'}`;
  const matchingIndexes = async () => {
    const texts = (await options.allTextContents()).map(text => text.replace(/\s+/g, ' ').trim());
    return texts.flatMap((text, index) =>
      text.startsWith(`${triple.option_prefix} `) && text.includes(expectedStatus) ? [index] : []);
  };
  let matches = await matchingIndexes();
  if (matches.length === 0) {
    await page.getByTestId(testId).locator('input').fill(triple.option_prefix);
    await options.first().waitFor({ state: 'visible', timeout: 5_000 });
    matches = await matchingIndexes();
  }
  if (matches.length !== 1) {
    throw new Error(`the visible signature option did not uniquely match the real capability triple (${matches.length})`);
  }
  return options.nth(matches[0]);
}

async function selectCapabilityOption(page, testId, triple) {
  await waitSelectEnabled(page, testId);
  await page.getByTestId(testId).click();
  const option = await matchingCapabilityOption(page, testId, triple);
  await option.waitFor({ state: 'visible' });
  await option.click();
}

async function selectConfiguration(page, classification, profileId) {
  const signature = pickAvailableSignature(classification);
  await selectCapabilityOption(page, 'pqc-payment-signature-selector', signature);
  const profile = capabilityPayload.tls_profiles.find(value => value.id === profileId);
  if (!profile) throw new Error(`the real capabilities response omitted TLS profile ${profileId}`);
  const profileLabel = `${profile.id} · TLS ${profile.tls_version} / ${profile.expected_group}`;
  await selectVisibleOption(page, 'pqc-payment-tls-profile-selector', profileLabel);
  return {
    algorithm: {
      algorithm_id: signature.algorithm_id,
      parameter_set_id: signature.parameter_set_id,
      implementation_id: signature.implementation_id
    },
    tls_profile_id: profile.id,
    expected_group: profile.expected_group
  };
}

async function readCreateResponse(response) {
  if (!response) throw new Error('the browser did not observe the real create-run response');
  if (response.status() < 200 || response.status() >= 300) throw new Error(`create-run HTTP status ${response.status()}`);
  let json;
  try {
    json = await response.json();
  } catch {
    throw new Error('create-run response was not valid JSON');
  }
  const payload = normalizeControl(response.status(), json);
  if (typeof payload?.run_id !== 'string' || typeof payload?.dataset_id !== 'string') {
    throw new Error('create-run response did not contain the canonical Run and Dataset ids');
  }
  return { run_id: payload.run_id, dataset_id: payload.dataset_id };
}

function createPostPath() {
  return `${API_PREFIX}/runs`;
}

async function createDataset(page, count, seed) {
  if (!Number.isInteger(seed) || seed < 0 || seed > 0xffffffff) {
    throw new Error('PQFIN_P08_SEED must be a fixed uint32 seed');
  }
  const countLabel = count === 1000 ? '1,000 笔' : `${count} 笔`;
  await page.getByTestId('pqc-payment-generation-count').getByText(countLabel, { exact: true }).click();
  await page.getByTestId('pqc-payment-seed').locator('input').fill(String(seed));
  // NInputNumber commits its numeric model on blur, as in normal keyboard use.
  await page.getByTestId('pqc-payment-seed').locator('input').press('Tab');
  await waitButtonEnabled(page, 'pqc-payment-generate');
  const responsePromise = page.waitForResponse(response =>
    response.request().method() === 'POST' && safePath(response.request()) === `${API_PREFIX}/datasets/generate`,
    { timeout: 30_000 }
  );
  void responsePromise.catch(() => {});
  await page.getByTestId('pqc-payment-generate').click();
  const response = await responsePromise;
  if (response.status() < 200 || response.status() >= 300) throw new Error(`dataset generate HTTP status ${response.status()}`);
  let dataset;
  try {
    dataset = normalizeControl(response.status(), await response.json());
  } catch {
    throw new Error('real dataset response failed the public control boundary');
  }
  const itemCount = Array.isArray(dataset?.items) ? dataset.items.length : null;
  if (typeof dataset?.dataset_id !== 'string' || dataset.state !== 'DRAFT' || dataset.seed !== seed || itemCount !== count) {
    throw new Error('real dataset response did not match the selected count');
  }
  await page.getByTestId('pqc-payment-freeze').waitFor({ state: 'visible' });
  await waitButtonEnabled(page, 'pqc-payment-freeze');
  const freezePromise = page.waitForResponse(reply =>
    reply.request().method() === 'POST' && safePath(reply.request()) === `${API_PREFIX}/datasets/${dataset.dataset_id}/freeze`,
    { timeout: 30_000 }
  );
  void freezePromise.catch(() => {});
  await page.getByTestId('pqc-payment-freeze').click();
  const frozenResponse = await freezePromise;
  if (frozenResponse.status() < 200 || frozenResponse.status() >= 300) throw new Error(`dataset freeze HTTP status ${frozenResponse.status()}`);
  let frozen;
  try {
    frozen = normalizeControl(frozenResponse.status(), await frozenResponse.json());
  } catch {
    throw new Error('real Dataset freeze response failed the public control boundary');
  }
  if (frozen?.dataset_id !== dataset.dataset_id || frozen?.state !== 'FROZEN' ||
      typeof frozen?.dataset_digest !== 'string' || !/^[0-9a-f]{64}$/.test(frozen.dataset_digest)) {
    throw new Error('real Dataset freeze response lacks the matching frozen digest');
  }
  outcome.dataset_ids.push(dataset.dataset_id);
  return { dataset_id: dataset.dataset_id, dataset_digest: frozen.dataset_digest, item_count: itemCount };
}

async function startRun(page, dataset, classification, profileId) {
  const selection = await selectConfiguration(page, classification, profileId);
  const createResponse = page.waitForResponse(response =>
    response.request().method() === 'POST' && safePath(response.request()) === createPostPath(),
    { timeout: 30_000 }
  );
  void createResponse.catch(() => {});
  const countBefore = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  await page.getByTestId('pqc-payment-start').click();
  const response = await createResponse;
  const created = await readCreateResponse(response);
  if (created.dataset_id !== dataset.dataset_id) throw new Error('Run response does not reference the just-frozen Dataset');
  await page.waitForURL(url => url.searchParams.get('run_id') === created.run_id, { timeout: 30_000 });
  const countAfter = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  assertGate(countAfter - countBefore === 1, 'one_real_create_run_post_per_start');
  if (!outcome.run_ids.includes(created.run_id)) outcome.run_ids.push(created.run_id);
  return { ...created, ...selection, dataset_digest: dataset.dataset_digest };
}

async function workbenchSummary(page, runId) {
  await page.locator('.run-identity').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: 20_000 });
  const summary = await page.locator('.summary-card .metric-tile').evaluateAll(nodes => nodes.map(node => ({
    label: node.querySelector('span')?.textContent?.trim() ?? '',
    value: node.querySelector('strong')?.textContent?.trim() ?? ''
  })));
  return Object.fromEntries(summary.map(entry => [entry.label, entry.value]));
}

async function waitWorkbenchTerminal(page, runId, timeoutMs = 660_000) {
  const state = page.getByTestId('pqc-current-run-state');
  const deadline = Date.now() + timeoutMs;
  let lastState = '';
  while (Date.now() < deadline) {
    const text = (await state.textContent().catch(() => ''))?.trim() ?? '';
    lastState = text;
    const terminal = [...TERMINAL_WORKBENCH.entries()].find(([label]) => text.includes(label));
    if (terminal) {
      return { label: terminal[0], state: terminal[1], counts: await workbenchSummary(page, runId) };
    }
    if (!ACTIVE_WORKBENCH.has(text)) await page.waitForTimeout(250);
    else await page.waitForTimeout(1_000);
  }
  throw new Error(`Run did not reach a terminal UI state before the bounded deadline (last=${sanitizedError(lastState)})`);
}

async function waitCockpitRun(page, runId, timeoutMs = 30_000) {
  await page.getByTestId('pqc-cockpit').waitFor({ state: 'visible' });
  await page.locator('.run-id-line').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: timeoutMs });
  await page.getByTestId('pqc-view-mode').waitFor({ state: 'visible', timeout: timeoutMs });
}

async function fixedSmoke(page) {
  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport);
    const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-payment-generation-count');
    await visibleTestIds(page, [
      'pqc-payment-generation-count', 'pqc-payment-seed', 'pqc-payment-generate',
      'pqc-payment-freeze', 'pqc-payment-signature-selector', 'pqc-payment-tls-profile-selector',
      'pqc-payment-start', 'pqc-payment-refresh', 'pqc-current-run-state', 'pqc-payment-pagination-50'
    ]);
    await capturePqcScreenshot(page, `workbench-${viewport.width}x${viewport.height}.png`);
    const cockpitPath = await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
    await visibleTestIds(page, [
      'pqc-cockpit', 'pqc-action-refresh', 'pqc-metric-accepted', 'pqc-metric-rejected',
      'pqc-metric-result-unknown', 'pqc-metric-batch-duration', 'pqc-acceptance-curve',
      'pqc-actual-tls-group', 'pqc-certificate-evidence', 'pqc-observation-binding', 'pqc-run-comparison'
    ]);
    await capturePqcScreenshot(page, `cockpit-${viewport.width}x${viewport.height}.png`);
    outcome.assertions.push({ name: `smoke_routes_${viewport.width}x${viewport.height}`, passed: true,
      detail: 'original login and both route-backed PQC views' });
    outcome.notes.push(`viewport ${viewport.width}x${viewport.height}: workbench ${workbenchPath}; cockpit ${cockpitPath}`);
  }
  await capabilityReady;
  assertGate(Boolean(capabilityPayload?.algorithms?.length && capabilityPayload?.tls_profiles?.length), 'real_capabilities_loaded');
}

async function runG01(page, seed) {
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-payment-generation-count');
  const dataset = await createDataset(page, 100, seed);
  const run = await startRun(page, dataset, 'classical', 'tls-classical-v1');
  const terminal = await waitWorkbenchTerminal(page, run.run_id);
  assertGate(['COMPLETED', 'COMPLETED_WITH_REJECTIONS'].includes(terminal.state), 'G01_real_run_terminal_success');
  assertGate(terminal.counts['指令已受理'] !== undefined && terminal.counts['验签拒绝'] !== undefined,
    'G01_ui_counts_observed');
  const rows = await page.locator('[data-testid="pqc-payment-pagination-50"] .n-data-table-tbody tr').count();
  assertGate(rows <= 50, 'G01_ui_table_at_most_50_rows', String(rows));
  outcome.notes.push(`G01 workbench route ${workbenchPath}; exact Run ${run.run_id}; Dataset ${dataset.dataset_id}`);
  outcome.g01 = { run_id: run.run_id, dataset_id: dataset.dataset_id, algorithm: run.algorithm,
    dataset_digest: dataset.dataset_digest,
    tls_profile_id: run.tls_profile_id, state: terminal.state, ui_counts: terminal.counts, visible_rows: rows };
}

async function nextTablePage(page) {
  const pagination = page.getByTestId('pqc-payment-pagination-50');
  const current = pagination.locator('.n-pagination-item--active');
  const previousText = await current.textContent();
  const pageTwo = pagination.locator('.n-pagination-item').filter({ hasText: /^2$/ }).first();
  if (await pageTwo.count()) await pageTwo.click();
  else await pagination.getByRole('button', { name: /下一页|next/i }).click();
  await page.waitForFunction(() => {
    const active = document.querySelector('[data-testid="pqc-payment-pagination-50"] .n-pagination-item--active');
    return active?.textContent?.trim() === '2';
  }, null, { timeout: 15_000 });
  const currentText = await pagination.locator('.n-pagination-item--active').textContent();
  assertGate(previousText?.trim() !== currentText?.trim() && currentText?.trim() === '2', 'G02_real_table_page_2');
}

async function runG02(page, seed) {
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-payment-generation-count');
  const dataset = await createDataset(page, 1000, seed);
  const run = await startRun(page, dataset, 'classical', 'tls-classical-v1');
  assertGate(new URL(page.url()).searchParams.get('run_id') === run.run_id, 'G02_created_run_is_in_url');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByTestId('pqc-payment-generation-count').waitFor({ state: 'visible', timeout: 30_000 });
  assertGate(new URL(page.url()).searchParams.get('run_id') === run.run_id, 'G02_refresh_preserves_exact_run_url');
  await page.locator('.run-identity').filter({ hasText: run.run_id }).waitFor({ state: 'visible', timeout: 30_000 });
  assertGate(await page.locator('.run-identity').filter({ hasText: run.run_id }).isVisible(), 'G02_refresh_GET_restores_exact_run');

  const cockpitPath = await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
  await waitCockpitRun(page, run.run_id);
  assertGate((await page.getByTestId('pqc-view-mode').textContent())?.includes('实时'), 'G02_cockpit_reopens_same_live_run');

  const workbenchUrl = new URL(workbenchPath, ORIGIN);
  workbenchUrl.searchParams.set('run_id', run.run_id);
  await page.goto(workbenchUrl.toString(), { waitUntil: 'domcontentloaded' });
  await page.getByTestId('pqc-payment-pagination-50').waitFor({ state: 'visible' });
  await page.locator('.run-identity').filter({ hasText: run.run_id }).waitFor({ state: 'visible', timeout: 30_000 });
  await page.waitForFunction(() =>
    document.querySelectorAll('[data-testid="pqc-payment-pagination-50"] .n-data-table-tbody tr').length === 50,
  null, { timeout: 30_000 });
  await nextTablePage(page);
  const visibleRows = await page.locator('[data-testid="pqc-payment-pagination-50"] .n-data-table-tbody tr').count();
  assertGate(visibleRows <= 50, 'G02_second_page_at_most_50_rows', String(visibleRows));
  assertGate(await page.getByTestId('pqc-payment-cancel').isVisible(), 'G02_same_run_cancel_control_visible');
  await page.waitForFunction(() => {
    const button = document.querySelector('[data-testid="pqc-payment-cancel"]');
    return button instanceof HTMLButtonElement && !button.disabled;
  }, null, { timeout: 15_000 });
  const cancelPath = `${API_PREFIX}/runs/${run.run_id}/cancel`;
  const cancelResponse = page.waitForResponse(response =>
    response.request().method() === 'POST' && safePath(response.request()) === cancelPath,
    { timeout: 30_000 }
  );
  void cancelResponse.catch(() => {});
  await page.getByTestId('pqc-payment-cancel').click();
  await cancelResponse;
  const terminal = await waitWorkbenchTerminal(page, run.run_id, 60_000);
  assertGate(['CANCELLED', 'RECOVERY_REQUIRED', 'FAILED'].includes(terminal.state), 'G02_cancellation_reaches_terminal_state');

  const createCount = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  const cancelCount = outcome.request_counts[`POST ${cancelPath}`] ?? 0;
  assertGate(createCount === 1, 'G02_no_duplicate_create_run_post', String(createCount));
  assertGate(cancelCount === 1, 'G02_exactly_one_same_run_cancel_post', String(cancelCount));
  assertGate(Object.values(outcome.max_outstanding_by_interface).every(value => value <= 1), 'G02_same_interface_max_one_inflight');
  await capturePqcScreenshot(page, 'g02-workbench-cancelled.png');
  const runReadPrefix = `GET ${API_PREFIX}/runs/${run.run_id}`;
  const readsBeforeLeave = Object.entries(outcome.request_counts)
    .filter(([key]) => key.startsWith(runReadPrefix))
    .reduce((total, [, count]) => total + count, 0);
  await page.close();
  await new Promise(resolve => setTimeout(resolve, 5_000));
  const readsAfterLeave = Object.entries(outcome.request_counts)
    .filter(([key]) => key.startsWith(runReadPrefix))
    .reduce((total, [, count]) => total + count, 0);
  assertGate(readsAfterLeave === readsBeforeLeave, 'G02_no_run_poll_after_page_cleanup');
  outcome.g02 = { run_id: run.run_id, dataset_id: dataset.dataset_id, state: terminal.state,
    dataset_digest: dataset.dataset_digest, algorithm: run.algorithm, tls_profile_id: run.tls_profile_id,
    ui_counts: terminal.counts,
    create_run_posts: createCount, cancel_posts: cancelCount, visible_rows_page_2: visibleRows,
    run_reads_before_page_cleanup: readsBeforeLeave, run_reads_after_page_cleanup: readsAfterLeave,
    workbench_path: workbenchPath, cockpit_path: cockpitPath };
}

async function runG03(page) {
  await openMenuPage(page, '模拟付款工作台', 'pqc-payment-signature-selector');
  const realCapabilities = await capabilityReady;
  const unavailable = pickUnbuiltSignature();
  await waitSelectEnabled(page, 'pqc-payment-signature-selector');
  await page.getByTestId('pqc-payment-signature-selector').click();
  const options = page.locator('.n-base-select-menu:visible .n-base-select-option');
  await options.first().waitFor({ state: 'visible' });
  const optionTexts = (await options.allTextContents()).map(text => text.replace(/\s+/g, ' ').trim());
  const unavailableOption = await matchingCapabilityOption(page, 'pqc-payment-signature-selector', unavailable);
  assertGate(await unavailableOption.isVisible(), 'G03_actual_unbuilt_signature_visible');
  const disabled = await unavailableOption.evaluate(node => node.classList.contains('n-base-select-option--disabled'));
  assertGate(disabled, 'G03_actual_unbuilt_signature_refused_by_picker',
    `${unavailable.option_prefix} · 不可用 · 原因：${unavailable.reason_code ?? '未提供原因'}`);
  const kemRows = realCapabilities.algorithms.filter(entry => entry?.manifest?.kind === 'kem');
  const excludedKems = kemRows.every(entry => {
    const label = `${entry.manifest.algorithm_id} / ${entry.manifest.parameter_set_id} / ${entry.manifest.implementation_id}`;
    return !optionTexts.some(option => option.includes(label));
  });
  assertGate(kemRows.length > 0 && excludedKems, 'G03_kem_not_present_in_signature_picker');
  const pickerInput = page.getByTestId('pqc-payment-signature-selector').locator('input');
  const beforeSelection = await pickerInput.inputValue();
  await unavailableOption.click();
  assertGate(await pickerInput.inputValue() === beforeSelection &&
    !(await unavailableOption.evaluate(node => node.classList.contains('n-base-select-option--selected'))),
    'G03_disabled_unbuilt_option_cannot_be_selected');
  await page.keyboard.press('Escape');
  const startDisabled = await page.getByTestId('pqc-payment-start').isDisabled();
  assertGate(startDisabled, 'G03_unavailable_capability_cannot_start_run');
  const createCount = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  assertGate(createCount === 0, 'G03_unavailable_selection_did_not_post_create_run');
  outcome.g03 = { capability: unavailable.algorithm_id, parameter_set_id: unavailable.parameter_set_id,
    implementation_id: unavailable.implementation_id,
    reason_code: 'NATIVE_UNAVAILABLE', disabled: true, kem_options_excluded: kemRows.length > 0,
    create_run_posts: createCount, backend_preflight: 'root-owned actual fixture assertion required' };
  outcome.required_external_evidence.push({
    case: 'G03_POST_PREFLIGHT_REFUSED_BEFORE_BUSINESS_CREATE',
    status: 'NOT_EXERCISED_BY_BROWSER',
    reason: 'The real UI disables an unbuilt option, so this driver does not forge a create POST outside the rendered control path.'
  });
}

async function waitCockpitCommitted(page, runId, expectedGroup, timeoutMs = 30_000) {
  await waitCockpitRun(page, runId, timeoutMs);
  const group = page.getByTestId('pqc-actual-tls-group');
  const binding = page.getByTestId('pqc-observation-binding');
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const text = (await group.textContent()) ?? '';
    const observation = (await binding.textContent()) ?? '';
    if (hasExactActualGroup(text, expectedGroup) && observation.includes(runId) && /request\s+[A-Za-z0-9-]{20,}/i.test(observation)) return;
    await page.waitForTimeout(500);
  }
  throw new Error('actual packet-bound TLS group or Run/packet/request observation did not load');
}

async function runG05(page, seed) {
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-payment-generation-count');
  const dataset = await createDataset(page, 100, seed);
  const classicalRun = await startRun(page, dataset, 'classical', 'tls-classical-v1');
  const classicalTerminal = await waitWorkbenchTerminal(page, classicalRun.run_id);
  assertGate(['COMPLETED', 'COMPLETED_WITH_REJECTIONS'].includes(classicalTerminal.state), 'G05_classical_real_run_completed');
  const pqcRun = await startRun(page, dataset, 'pqc', 'tls-hybrid-v1');
  const pqcTerminal = await waitWorkbenchTerminal(page, pqcRun.run_id);
  assertGate(['COMPLETED', 'COMPLETED_WITH_REJECTIONS'].includes(pqcTerminal.state), 'G05_pqc_real_run_completed');
  assertGate((outcome.request_counts[`POST ${createPostPath()}`] ?? 0) === 2, 'G05_exactly_two_real_create_posts');

  const cockpitPath = await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
  await waitCockpitRun(page, pqcRun.run_id);
  await waitCockpitCommitted(page, pqcRun.run_id, 'X25519MLKEM768', 60_000);
  const actualGroup = (await page.getByTestId('pqc-actual-tls-group').textContent())?.trim() ?? '';
  const bindingText = (await page.getByTestId('pqc-observation-binding').textContent())?.trim() ?? '';
  const certificateText = (await page.getByTestId('pqc-certificate-evidence').textContent())?.trim() ?? '';
  assertGate(hasExactActualGroup(actualGroup, 'X25519MLKEM768'), 'G05_actual_hybrid_tls_group_from_observation');
  assertGate(bindingText.includes(pqcRun.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(bindingText),
    'G05_observation_bound_to_exact_run_packet_request');
  assertGate(certificateText.includes('localhost') && certificateText.includes('ECDSA P-256'),
    'G05_public_certificate_facts_present');

  const comparison = page.getByTestId('pqc-run-comparison');
  await comparison.waitFor({ state: 'visible' });
  await page.waitForFunction(ids => {
    const nodes = [...document.querySelectorAll('[data-testid="pqc-run-comparison"] [data-testid="pqc-action-open-run"]')];
    const values = nodes.map(node => node.getAttribute('data-run-id'));
    return ids.every(id => values.includes(id));
  }, [classicalRun.run_id, pqcRun.run_id], { timeout: 60_000 });
  const comparisonText = (await comparison.textContent()) ?? '';
  assertGate(comparisonText.includes('存在比较差异') || comparisonText.includes('组合变化'), 'G05_real_saved_runs_show_comparison_caveat');

  await comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${classicalRun.run_id}"]`).click();
  await waitCockpitCommitted(page, classicalRun.run_id, 'X25519', 60_000);
  const classicalGroup = (await page.getByTestId('pqc-actual-tls-group').textContent())?.trim() ?? '';
  const classicalBinding = (await page.getByTestId('pqc-observation-binding').textContent())?.trim() ?? '';
  const classicalCertificate = (await page.getByTestId('pqc-certificate-evidence').textContent())?.trim() ?? '';
  assertGate(hasExactActualGroup(classicalGroup, 'X25519'), 'G05_actual_classical_tls_group_from_observation');
  assertGate(classicalBinding.includes(classicalRun.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(classicalBinding),
    'G05_classical_observation_bound_to_exact_run_packet_request');
  assertGate(classicalCertificate.includes('localhost') && classicalCertificate.includes('ECDSA P-256'),
    'G05_classical_public_certificate_facts_present');
  await comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${pqcRun.run_id}"]`).click();
  await waitCockpitCommitted(page, pqcRun.run_id, 'X25519MLKEM768', 60_000);
  await capturePqcScreenshot(page, 'g05-cockpit-real-comparison.png');
  outcome.g05 = {
    dataset_id: dataset.dataset_id,
    dataset_digest: dataset.dataset_digest,
    classical_run_id: classicalRun.run_id,
    pqc_run_id: pqcRun.run_id,
    classical_algorithm: classicalRun.algorithm,
    pqc_algorithm: pqcRun.algorithm,
    classical_profile: classicalRun.tls_profile_id,
    pqc_profile: pqcRun.tls_profile_id,
    classical_state: classicalTerminal.state,
    pqc_state: pqcTerminal.state,
    classical_ui_counts: classicalTerminal.counts,
    pqc_ui_counts: pqcTerminal.counts,
    actual_tls_group: actualGroup,
    exact_observation_binding_visible: true,
    public_certificate_facts_visible: true,
    classical_actual_tls_group: classicalGroup,
    classical_observation_binding_visible: true,
    classical_public_certificate_facts_visible: true,
    comparison_visible: true,
    comparison_run_ids: [classicalRun.run_id, pqcRun.run_id],
    workbench_path: workbenchPath,
    cockpit_path: cockpitPath
  };
}

async function runG06(page) {
  const facts = [];
  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport);
    await openMenuPage(page, '模拟付款工作台', 'pqc-payment-pagination-50');
    await visibleTestIds(page, ['pqc-payment-generation-count', 'pqc-payment-generate', 'pqc-payment-freeze',
      'pqc-payment-signature-selector', 'pqc-payment-tls-profile-selector', 'pqc-payment-start', 'pqc-payment-refresh']);
    const workbench = await layoutFacts(page, 'pqc-payment-pagination-50');
    assertGate(workbench.document_scroll_width <= workbench.viewport_width + 1, `G06_workbench_no_horizontal_overflow_${viewport.width}`);
    assertGate(workbench.table_rows <= 50, `G06_workbench_at_most_50_rows_${viewport.width}`);
    assertGate(workbench.serious_testid_overlaps.length === 0, `G06_workbench_no_serious_testid_overlap_${viewport.width}`);
    await capturePqcScreenshot(page, `workbench-${viewport.width}x${viewport.height}.png`);

    await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
    await visibleTestIds(page, ['pqc-action-refresh', 'pqc-metric-accepted', 'pqc-metric-rejected',
      'pqc-metric-result-unknown', 'pqc-metric-batch-duration', 'pqc-acceptance-curve',
      'pqc-actual-tls-group', 'pqc-certificate-evidence', 'pqc-observation-binding']);
    const cockpit = await layoutFacts(page, 'pqc-cockpit');
    assertGate(cockpit.document_scroll_width <= cockpit.viewport_width + 1, `G06_cockpit_no_horizontal_overflow_${viewport.width}`);
    assertGate(cockpit.serious_testid_overlaps.length === 0, `G06_cockpit_no_serious_testid_overlap_${viewport.width}`);
    await capturePqcScreenshot(page, `cockpit-${viewport.width}x${viewport.height}.png`);
    facts.push({ viewport, workbench, cockpit });
  }
  outcome.g06 = { layouts: facts, route_interactions: 'real authenticated route navigation' };
}

async function assertNoConsoleOrPageErrors() {
  await Promise.all(responseObservations);
  assertGate(outcome.errors.length === 0, 'no_console_page_or_control_request_errors',
    `${outcome.errors.length} redacted browser/API error records`);
}

async function assertRequestConcurrency() {
  assertGate(Object.values(outcome.max_outstanding_by_interface).every(value => value <= 1),
    'same_control_interface_has_at_most_one_uncompleted_request');
}

async function writeOutcome() {
  await mkdir(OUTPUT, { recursive: true, mode: 0o700 });
  const file = path.join(OUTPUT, 'browser-observation.json');
  await writeFile(file, `${JSON.stringify(outcome, null, 2)}\n`, { mode: 0o600 });
  await chmod(file, 0o600);
  process.stdout.write(`${JSON.stringify({ ...outcome, output_file: file })}\n`);
}

async function main() {
  if (!ALLOWED_GATES.has(GATE)) throw new Error('PQFIN_P08_GATE must be fixed or one P08-Gxx case');
  if (!OUTPUT || !path.isAbsolute(OUTPUT)) throw new Error('PQFIN_P08_OUTPUT must be an absolute gate-owned path');
  const browserLibraryPath = process.env.PQFIN_P08_BROWSER_LIBRARY_PATH;
  if (!browserLibraryPath || !path.isAbsolute(browserLibraryPath)) {
    throw new Error('private Playwright browser library path is required');
  }
  await mkdir(OUTPUT, { recursive: true, mode: 0o700 });
  const playwrightVersion = require('@playwright/test/package.json').version;
  assertGate(playwrightVersion === '1.59.1', 'fixed_playwright_1_59_1', playwrightVersion);
  outcome.playwright_version = playwrightVersion;
  credentials = await readCredentials();
  const browser = await chromium.launch({ headless: true, env: { ...process.env, LD_LIBRARY_PATH: browserLibraryPath, FONTCONFIG_FILE: process.env.PQFIN_P08_FONT_CONFIG } });
  ownedBrowser = browser;
  try {
    const context = await browser.newContext({ viewport: VIEWPORTS[0], locale: 'zh-CN' });
    const page = await context.newPage();
    activePage = page;
    page.setDefaultTimeout(20_000);
    capturePage(page);
    await realLogin(page);

    if (GATE === 'fixed') await fixedSmoke(page);
    else if (GATE === 'P08-G01') await runG01(page, readSeed());
    else if (GATE === 'P08-G02') await runG02(page, readSeed());
    else if (GATE === 'P08-G03') await runG03(page);
    else if (GATE === 'P08-G05') await runG05(page, readSeed());
    else if (GATE === 'P08-G06') await runG06(page);

    await assertRequestConcurrency();
    await assertNoConsoleOrPageErrors();
    outcome.status = 'OBSERVED';
    await context.close();
  } catch (error) {
    if (activePage) await captureFailureContext(activePage);
    throw error;
  } finally {
    activePage = null;
    await browser.close();
    ownedBrowser = null;
  }
}

async function entry() {
  try {
    await main();
  } catch (error) {
    outcome.status = 'ERROR';
    outcome.errors.push({ kind: 'driver', message: sanitizedError(error) });
    process.exitCode = 1;
  } finally {
    try {
      await writeOutcome();
    } catch {
      process.stderr.write('P08 browser observation could not be written to its private output directory\n');
      process.exitCode = 1;
    }
    credentials = null;
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) void entry();
