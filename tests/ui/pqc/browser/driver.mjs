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
import { createManagedBatches, selectLeaves, submitGroup, openOnlyChild } from './experiment-flow.mjs';


const require = createRequire(import.meta.url);
const ORIGIN = 'http://127.0.0.1:20527';
const API_PREFIX = '/api/v1/business/pqc/v1';
const flow = { normalizeControl, safePath, prefix: API_PREFIX };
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
const requestOwners = new WeakMap();
let pageSequence = 0;
outcome.request_overlaps = [];
outcome.retired_reads = [];
outcome.resource_failures = [];
const unavailableBodies = [];
const validatedResponses = new Set();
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

const uiRequestTimes = [];
async function waitForUiBudget(page, reserve = 50) {
  // Observe all ordinary API traffic, including auth/menu bootstrap. Reserve
  // room for the next real UI action under the unchanged 100/60s Guard.
  while (true) {
    const cutoff = Date.now() - 61000;
    while (uiRequestTimes.length && uiRequestTimes[0] < cutoff) uiRequestTimes.shift();
    if (uiRequestTimes.length <= 90 - reserve) return;
    await page.waitForTimeout(1000);
  }
}

function finishRequest(request) {
  const owner = requestOwners.get(request);
  if (owner) {
    const timing=request.timing();
    owner.started_at=timing.startTime;
    owner.response_end_at=timing.responseEnd>=0 ? timing.startTime+timing.responseEnd : null;
  }
  const key = activeRequests.get(request);
  if (!key) return;
  activeRequests.delete(request);
  const next = Math.max(0, (pendingRequests.get(key) ?? 1) - 1);
  pendingRequests.set(key, next);
}

function capturePage(page) {
  const pageId = ++pageSequence;
  let documentId = 0;
  page.on('request', request => {
    const pathname = safePath(request);
    if (request.isNavigationRequest() && request.frame() === page.mainFrame()) documentId += 1;
    if (pathname.startsWith('/api/v1/')) uiRequestTimes.push(Date.now());
    if (!pathname.startsWith(API_PREFIX)) return;
    const key = `${request.method().toUpperCase()} ${pathname}`;
    const owner = { page: pageId, document: documentId, response_seen: false, failure: null,started_at:request.timing().startTime,response_end_at:null };
    for (const [older, olderKey] of activeRequests) {
      if (olderKey === key) outcome.request_overlaps.push({interface:key, previous:requestOwners.get(older), next:owner});
    }
    requestOwners.set(request, owner);
    updateRequestCount(key);
    activeRequests.set(request, key);
    const next = (pendingRequests.get(key) ?? 0) + 1;
    pendingRequests.set(key, next);
    outcome.max_outstanding_by_interface[key] = Math.max(outcome.max_outstanding_by_interface[key] ?? 0, next);
  });
  page.on('requestfinished', finishRequest);
  page.on('requestfailed', request => {
    const owner = requestOwners.get(request);
    if (owner) owner.failure = request.failure()?.errorText ?? 'unknown';
    finishRequest(request);
    const pathname = safePath(request);
    const failure = request.failure()?.errorText ?? '';
    if (failure !== 'net::ERR_ABORTED') {
      const url = new URL(request.url());
      outcome.resource_failures.push({origin:url.origin,pathname:url.pathname,failure});
    }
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
    const owner = requestOwners.get(response.request());
    if (owner) owner.response_seen = true;
    const pathname = safePath(response.request());
    if (pathname.startsWith(API_PREFIX)) {
      const httpStatus = response.status();
      responseObservations.push(response.json().then(envelope => {
        const code = typeof envelope?.code === 'string' && /^\d{4}$/.test(envelope.code) ? envelope.code : '[invalid]';
        if (httpStatus < 200 || httpStatus >= 300 || code !== '0000') {
          outcome.errors.push({ kind: 'control.response', message: `${response.request().method()} ${pathname} HTTP ${httpStatus} code ${code}` });
        } else validatedResponses.add(`${response.request().method()} ${pathname}`);
      }).catch(error => {
        unavailableBodies.push({request:response.request(),owner,key:`${response.request().method()} ${pathname}`,message:`${response.request().method()} ${pathname} HTTP ${httpStatus} invalid JSON envelope`,diagnostic:sanitizedError(error)});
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
  const profile = capabilityPayload.tls_profiles.find(value => value.id === profileId);
  if (!profile) throw new Error('Verified TLS Profile is unavailable');
  await selectLeaves(page, [signature], [profileId === 'tls-classical-v1' ? 'ke-classical-x25519' : 'ke-hybrid-x25519-mlkem768']);
  return { algorithm: {algorithm_id:signature.algorithm_id,parameter_set_id:signature.parameter_set_id,implementation_id:signature.implementation_id}, tls_profile_id:profile.id, expected_group:profile.expected_group };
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
  return `${API_PREFIX}/experiments`;
}

async function createDataset(page, count, _legacySeed) {
  const [dataset] = await createManagedBatches(page, [count], flow);
  outcome.dataset_ids.push(dataset.dataset_id);
  assertGate(await page.getByTestId('pqc-payment-seed').count() === 0, 'managed_creation_has_no_seed_input');
  assertGate(await page.getByTestId('pqc-payment-freeze').count() === 0, 'managed_creation_has_no_freeze_action');
  await page.getByTestId('pqc-experiment-settings').getByRole('button', {name:'查看',exact:true}).first().click();
  return { dataset_id:dataset.dataset_id, dataset_digest:dataset.dataset_digest, item_count:dataset.item_count, seed:dataset.seed };
}

async function startRun(page, dataset, classification, profileId) {
  const selection = await selectConfiguration(page, classification, profileId);
  const countBefore = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  const {group} = await submitGroup(page, flow);
  const created = await openOnlyChild(page, group, flow);
  assertGate(created.dataset_id === dataset.dataset_id, 'single_case_reuses_exact_dataset');
  assertGate((outcome.request_counts[`POST ${createPostPath()}`] ?? 0) - countBefore === 1, 'one_real_create_group_post_per_start');
  outcome.group_ids ??= []; outcome.group_ids.push(group.experiment_id);
  if (!outcome.run_ids.includes(created.run_id)) outcome.run_ids.push(created.run_id);
  return {...created,...selection,dataset_digest:dataset.dataset_digest};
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
    if (outcome.errors.some(item => item.kind === 'control.response')) {
      throw new Error('A control response failed while opening the Run; recorded response metadata is authoritative');
    }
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
    const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
    await visibleTestIds(page, [
      'pqc-experiment-settings', 'pqc-dataset-add',
      'pqc-signatures-clear', 'pqc-keys-clear',
      'pqc-experiment-start', 'pqc-payment-refresh', 'pqc-current-run-state', 'pqc-payment-pagination-50'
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
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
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
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
  const dataset = await createDataset(page, 1000, seed);
  const run = await startRun(page, dataset, 'classical', 'tls-classical-v1');
  assertGate(new URL(page.url()).searchParams.get('run_id') === run.run_id, 'G02_created_run_is_in_url');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.getByTestId('pqc-experiment-settings').waitFor({ state: 'visible', timeout: 30_000 });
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
  await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
  const realCapabilities = await capabilityReady;
  const unavailable = pickUnbuiltSignature();
  const leaf = page.getByTestId(`pqc-signature-leaf-${unavailable.algorithm_id}-${unavailable.parameter_set_id}-${unavailable.implementation_id}`);
  await leaf.waitFor({state:'visible'});
  assertGate(await leaf.evaluate(node => node.classList.contains('n-checkbox--disabled')), 'G03_actual_unbuilt_signature_refused_by_picker');
  const kemRows = realCapabilities.algorithms.filter(entry => entry.manifest.kind === 'kem');
  for (const entry of kemRows) assertGate(await page.getByTestId(`pqc-signature-leaf-${entry.manifest.algorithm_id}-${entry.manifest.parameter_set_id}-${entry.manifest.implementation_id}`).count() === 0, 'G03_KEM_is_not_business_signature');
  assertGate(await page.getByTestId('pqc-ke-leaf-ke-hybrid-x25519-mlkem768').isVisible(), 'G03_independent_TLS_KEM_selection_visible');
  assertGate(await page.getByTestId('pqc-experiment-start').isDisabled(), 'G03_invalid_selection_cannot_submit');
  const createCount = outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  assertGate(createCount === 0, 'G03_no_create_request');
  outcome.g03 = {capability:unavailable.algorithm_id,parameter_set_id:unavailable.parameter_set_id,implementation_id:unavailable.implementation_id,reason_code:'NATIVE_UNAVAILABLE',disabled:true,kem_options_excluded:kemRows.length>0,create_run_posts:createCount};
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

async function runG05(page, _legacySeed) {
  async function progress(stage) {
    const visible = await page.evaluate(() => ({
      group: document.querySelector('[data-testid="pqc-group-status"]')?.textContent?.trim() ?? null,
      run: document.querySelector('[data-testid="pqc-current-run-state"]')?.textContent?.trim() ?? null
    }));
    await writeFile(path.join(OUTPUT, 'progress.json'), JSON.stringify({stage, visible, request_count: Object.values(outcome.request_counts).reduce((a,b)=>a+b,0), errors:outcome.errors.slice(-5)},null,2)+'\n',{mode:0o600});
  }
  const workbenchPath = await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
  const datasets = await createManagedBatches(page, [1,100], flow);
  outcome.dataset_ids.push(...datasets.map(item => item.dataset_id));
  const signatures = ['ecdsa','ml-dsa'].map(id => {
    const value = capabilityPayload.algorithms.find(item => item.manifest.algorithm_id === id && item.manifest.kind === 'signature' && item.capability.available);
    if (!value) throw new Error(`Required real signature unavailable: ${id}`);
    return capabilityTriple(value);
  });
  const keys = ['ke-classical-x25519','ke-hybrid-x25519-mlkem768'];
  const rows = [], groups = [];
  async function collect(submitted) {
    const {group,preview} = submitted;
    groups.push({experiment_id:group.experiment_id,case_count:group.case_count,planned_item_executions:group.planned_item_executions});
    await progress('waiting-group-' + groups.length);
    await page.waitForFunction(() => ['COMPLETED','COMPLETED_WITH_REJECTIONS','FAILED','PARTIAL_FAILED','CANCELLED','PARTIAL_CANCELLED','RECOVERY_REQUIRED'].includes(document.querySelector('[data-testid="pqc-group-status"]')?.textContent?.trim()), null, {timeout:600000});
    assertGate(['COMPLETED','COMPLETED_WITH_REJECTIONS'].includes((await page.getByTestId('pqc-group-status').textContent())?.trim()), 'G05_group_completed_without_execution_failure');
    const buttons = page.getByTestId('pqc-group-open-run');
    assertGate(await buttons.count() === group.case_count, 'G05_all_combinations_visible');
    const runIds = await buttons.evaluateAll(nodes => nodes.map(node => node.getAttribute('data-run-id')));
    assertGate(new Set(runIds).size === group.case_count, 'G05_unique_reserved_Run_IDs');
    for (let index=0; index<runIds.length; index+=1) {
      await waitForUiBudget(page);
      const runId=runIds[index], expected=preview.cases[index];
      const caseStarted=Date.now();
      await page.locator(`[data-testid="pqc-group-open-run"][data-run-id="${runId}"]`).click();
      await page.waitForURL(value => value.searchParams.get('run_id') === runId);
      await progress('group-' + groups.length + '-case-' + (index+1) + '-workbench');
      const terminal=await waitWorkbenchTerminal(page,runId);
      await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
      await progress('group-' + groups.length + '-case-' + (index+1) + '-cockpit');
      await waitCockpitCommitted(page,runId,expected.key_establishment.expected_group,60000);
      const actual=(await page.getByTestId('pqc-actual-tls-group').textContent())?.trim() ?? '';
      const certificate=(await page.getByTestId('pqc-certificate-evidence').textContent()) ?? '';
      assertGate(hasExactActualGroup(actual,expected.key_establishment.expected_group),'G05_actual_packet_group_matches_binding');
      assertGate(certificate.includes('ECDSA P-256'),'G05_classical_certificate_remains_separate');
      rows.push({run_id:runId,experiment_id:group.experiment_id,dataset_id:expected.dataset.dataset_id,dataset_digest:expected.dataset.dataset_digest,algorithm:expected.signature.selection,tls_profile_id:expected.key_establishment.tls_profile_id,scenario:expected.scenario,state:terminal.state,ui_counts:terminal.counts,actual_group:actual});
      outcome.run_ids.push(runId);
      await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
      // Preserve the unchanged 100/minute Guard policy while inspecting every
      // child through real UI controls. No interception or limiter reset.
      const remaining=20000-(Date.now()-caseStarted);
      if (remaining>0) await page.waitForTimeout(remaining);
    }
    await waitForUiBudget(page);
    await page.goto(`${ORIGIN}${workbenchPath}?experiment_id=${group.experiment_id}`,{waitUntil:'domcontentloaded'});
    await page.getByTestId('pqc-group-status').waitFor({state:'visible'});
  }
  await selectLeaves(page,signatures,keys);
  const first=await submitGroup(page,flow);
  assertGate(first.group.case_count===8 && first.group.planned_item_executions===404,'G05_eight_real_Run_404_records');
  const creationCount=outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  const context=page.context();
  await page.close();
  page=await context.newPage();
  activePage=page;
  page.setDefaultTimeout(20000);
  capturePage(page);
  // Authentication is scoped to each tab by the application. A reopened tab
  // uses the ordinary login form before restoring the saved experiment URL.
  await realLogin(page);
  await page.goto(`${ORIGIN}${workbenchPath}?experiment_id=${first.group.experiment_id}`,{waitUntil:'domcontentloaded'});
  await page.getByTestId('pqc-group-status').waitFor({state:'visible'});
  assertGate((outcome.request_counts[`POST ${createPostPath()}`] ?? 0)===creationCount,'G07_close_and_reopen_reads_the_same_persistent_group');
  await collect(first);
  const oldLink=rows[0];
  await waitForUiBudget(page);
  const cockpitPath=await openMenuPage(page,'实验驾驶舱','pqc-cockpit');
  await page.goto(`${ORIGIN}${cockpitPath}?run_id=${oldLink.run_id}`,{waitUntil:'domcontentloaded'});
  await waitCockpitCommitted(page,oldLink.run_id,oldLink.tls_profile_id==='tls-classical-v1'?'X25519':'X25519MLKEM768',60000);
  assertGate((outcome.request_counts[`POST ${createPostPath()}`] ?? 0)===creationCount,'G08_old_run_only_link_restores_without_creation');
  await waitForUiBudget(page);
  await page.goto(`${ORIGIN}${workbenchPath}?experiment_id=${first.group.experiment_id}`,{waitUntil:'domcontentloaded'});
  await page.getByTestId('pqc-group-status').waitFor({state:'visible'});
  const beforeRefresh=outcome.request_counts[`POST ${createPostPath()}`] ?? 0;
  await waitForUiBudget(page);
  await page.reload({waitUntil:'domcontentloaded'});
  await page.getByTestId('pqc-group-status').waitFor({state:'visible'});
  assertGate((outcome.request_counts[`POST ${createPostPath()}`] ?? 0)===beforeRefresh,'G05_refresh_is_read_only');
  if (process.env.PQFIN_EXPERIMENT_E2E==='true') {
    await waitForUiBudget(page);
    await page.getByRole('button',{name:'复用配置',exact:true}).click();
    const second=await submitGroup(page,flow);
    assertGate(second.group.experiment_id!==first.group.experiment_id,'G10_reuse_creates_new_group');
    assertGate(JSON.stringify(second.preview.normalized_selection)===JSON.stringify(first.preview.normalized_selection),'G10_reuse_keeps_exact_dataset_and_parameters');
    await collect(second);
    if (capabilityPayload.demo_mode) {
      await waitForUiBudget(page);
      await page.getByRole('button',{name:'复用配置',exact:true}).click();
      await selectLeaves(page,signatures,keys,['normal','first-amount-plus-one']);
      const faults=await submitGroup(page,flow);
      assertGate(faults.group.case_count===16 && faults.group.planned_item_executions===808,'G10_fault_matrix_has_sixteen_cases_808_records');
      await collect(faults);
    }
    assertGate(new Set(outcome.run_ids).size===outcome.run_ids.length,'G10_no_Run_identity_reused');
  }
  outcome.group_ids=groups.map(item=>item.experiment_id);
  outcome.g05={experiment_group:true,groups,rows,full_e2e:process.env.PQFIN_EXPERIMENT_E2E==='true',workbench_path:workbenchPath};
}
async function runG06(page) {
  const facts = [];
  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport);
    await openMenuPage(page, '模拟付款工作台', 'pqc-payment-pagination-50');
    await visibleTestIds(page, ['pqc-experiment-settings', 'pqc-dataset-add',
      'pqc-signatures-clear', 'pqc-keys-clear', 'pqc-experiment-start', 'pqc-payment-refresh']);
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

async function runReaders(page) {
  const group = process.env.PQFIN_READ_GROUP, run = process.env.PQFIN_READ_RUN;
  const expected = process.env.PQFIN_READ_TLS_GROUP;
  const workbench = await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
  await waitForUiBudget(page);
  await page.waitForLoadState('networkidle');
  await Promise.all(responseObservations);
  await page.goto(`${ORIGIN}${workbench}?experiment_id=${group}&run_id=${run}`, {waitUntil:'domcontentloaded'});
  await waitWorkbenchTerminal(page, run);
  for (let round=0; round<2; round+=1) {
    await waitForUiBudget(page);
    await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
    await waitCockpitCommitted(page, run, expected, 60000);
    await openMenuPage(page, '模拟付款工作台', 'pqc-experiment-settings');
    await waitWorkbenchTerminal(page, run);
  }
  await waitForUiBudget(page);
  await page.waitForLoadState('networkidle');
  await Promise.all(responseObservations);
  await page.goto(`${ORIGIN}${workbench}?experiment_id=${group}&run_id=${run}`, {waitUntil:'domcontentloaded'});
  await waitWorkbenchTerminal(page, run);
  await page.waitForLoadState('networkidle');
  await Promise.all(responseObservations);
  await page.reload({waitUntil:'domcontentloaded'});
  await waitWorkbenchTerminal(page, run);
  await waitForUiBudget(page);
  const dataset = process.env.PQFIN_READ_DATASET;
  const freshDataset = page.waitForResponse(response=>response.request().method()==='GET' && safePath(response.request())===`${API_PREFIX}/datasets/${dataset}`);
  await page.locator('tr').filter({hasText:dataset.slice(0,8)}).getByRole('button',{name:'查看',exact:true}).click();
  const datasetResponse=await freshDataset;
  assertGate(normalizeControl(datasetResponse.status(),await datasetResponse.json()).dataset_id===dataset,'reader_fresh_dataset_response_validated_through_actual_view_control');
  await page.waitForLoadState('networkidle');
  await Promise.all(responseObservations);
  assertGate(!Object.entries(outcome.request_counts).some(([key,count])=>key.startsWith('POST ') && count), 'reader_regression_is_read_only');
  outcome.readers = {group, run, actual_group: expected};
}

async function assertNoConsoleOrPageErrors() {
  await Promise.all(responseObservations);
  for (const row of unavailableBodies) {
    if (row.owner?.failure === 'net::ERR_ABORTED') outcome.retired_reads.push({message:row.message,reason:'document_or_view_read_aborted'});
    else if (row.owner?.response_end_at>0 && row.diagnostic.includes('Network.getResponseBody') && row.diagnostic.includes('No resource with given identifier found') && validatedResponses.has(row.key))
      outcome.retired_reads.push({message:row.message,diagnostic:row.diagnostic,reason:'completed_response_evicted_from_devtools; same immutable endpoint independently validated'});
    else outcome.errors.push({kind:'control.response',message:row.message,diagnostic:row.diagnostic});
  }
  assertGate(outcome.errors.length === 0, 'no_console_page_or_control_request_errors',
    `${outcome.errors.length} redacted browser/API error records`);
}

async function assertRequestConcurrency() {
  // The transport serializes read promises. DevTools may deliver the cancelled
  // request's failure event after its successor starts; keep those raw overlaps
  // as diagnostics, and assert concurrency among reads that remain live.
  const liveOverlaps=outcome.request_overlaps.filter(row=>{
    if (row.previous?.failure==='net::ERR_ABORTED' || row.next?.failure==='net::ERR_ABORTED') return false;
    return row.previous?.response_end_at==null || row.previous.response_end_at>row.next.started_at;
  });
  outcome.live_request_overlaps=liveOverlaps;
  assertGate(liveOverlaps.length===0,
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
  const browser = await chromium.launch({ headless: true, args:['--no-proxy-server'], env: process.platform === 'darwin' ? { ...process.env } : { ...process.env, LD_LIBRARY_PATH: browserLibraryPath, FONTCONFIG_FILE: process.env.PQFIN_P08_FONT_CONFIG } });
  ownedBrowser = browser;
  try {
    const context = await browser.newContext({ viewport: VIEWPORTS[0], locale: 'zh-CN' });
    const page = await context.newPage();
    activePage = page;
    page.setDefaultTimeout(20_000);
    capturePage(page);
    await realLogin(page);

    if (GATE === 'fixed' && process.env.PQFIN_EXPERIMENT_READERS === 'true') await runReaders(page);
    else if (GATE === 'fixed') await fixedSmoke(page);
    else if (GATE === 'P08-G01') await runG01(page, readSeed());
    else if (GATE === 'P08-G02') await runG02(page, readSeed());
    else if (GATE === 'P08-G03') await runG03(page);
    else if (GATE === 'P08-G05') await runG05(page, readSeed());
    else if (GATE === 'P08-G06') await runG06(page);

    await activePage.waitForLoadState('networkidle');
    await Promise.all(responseObservations);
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
