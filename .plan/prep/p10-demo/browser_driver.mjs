#!/usr/bin/env node
/**
 * P10 offline demo driver draft. Derived from the actual P08 browser driver's
 * login, selectors, response observation, count, detail, and history helpers.
 * It performs no direct API calls, route interception, request-body capture,
 * storage-state export, token injection, or test-result fabrication.
 *
 * This is preparation material, not an acceptance driver. The P10 config and
 * release stack do not exist in this directory yet.
 */
import { chromium } from '@playwright/test';
import { chmod, constants, mkdir, open, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { normalizeControl } from './boundary.ts';

const require = createRequire(import.meta.url);
const ORIGIN = 'http://127.0.0.1:19528';
const API_PREFIX = '/api/v1/business/pqc/v1';
const PHASE = process.env.PQFIN_P10_DEMO_PHASE;
const OUTPUT = process.env.PQFIN_P10_DEMO_OUTPUT;
const CREDENTIALS = process.env.PQFIN_P10_DEMO_ACTOR_FILE;
const DEMO_PLAN = process.env.PQFIN_P10_DEMO_PLAN;
const PRIOR_OBSERVATION = process.env.PQFIN_P10_DEMO_CREATE_OBSERVATION;
const PROFILE_ID = process.env.PQFIN_P10_DEMO_PROFILE_ID;
const PROJECT_ID = '75254d37-4d73-4381-a770-e906c23fa76c';
const ALLOWED_PHASES = new Set(['create', 'repeat-query']);
const VIEWPORT = { width: 1440, height: 900 };
const TERMINAL = new Map([
  ['已完成', 'COMPLETED'],
  ['存在验签拒绝', 'COMPLETED_WITH_REJECTIONS'],
  ['运行失败', 'FAILED'],
  ['已取消', 'CANCELLED'],
  ['结果待确认', 'RECOVERY_REQUIRED']
]);
const ACTIVE = new Set(['排队中', '预检中', '准备中', '运行中', '整理结果中']);
const CONTROL_METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE']);

const outcome = {
  schema: 'P10_OFFLINE_BROWSER_OBSERVATION_1',
  phase: PHASE ?? null,
  status: 'NOT_STARTED',
  formal_pass: false,
  assertions: [],
  run_ids: [],
  dataset_ids: [],
  request_counts: {},
  max_outstanding_by_interface: {},
  errors: [],
  screenshots: [],
  notes: [
    'Real signed-in browser flow against the fixed local release origin.',
    'No request bodies, credentials, tokens, storage state, traces, or videos are retained.',
    'This is an observation input; a separate P10 adapter owns ORM assertions and gate decisions.'
  ]
};

const pending = new Map();
const active = new Map();
const errorsSeen = new Set();
const responseChecks = [];
let actor = null;
let demoPlan = null;
let capabilities = null;
let capabilitiesResolve;
let capabilitiesReject;
const capabilitiesReady = new Promise((resolve, reject) => {
  capabilitiesResolve = resolve;
  capabilitiesReject = reject;
});
let ownedBrowser = null;
let activePage = null;

process.once('SIGTERM', () => {
  void (async () => {
    try { await ownedBrowser?.close(); }
    finally { process.exit(143); }
  })();
});

function check(ok, name, detail = '') {
  outcome.assertions.push({ name, passed: Boolean(ok), ...(detail ? { detail } : {}) });
  if (!ok) throw new Error(`P10 browser assertion failed: ${name}`);
}

function sanitizedError(value) {
  let text = typeof value === 'string' ? value : value?.message ?? String(value);
  for (const secret of [actor?.username, actor?.password]) {
    if (typeof secret === 'string' && secret) text = text.split(secret).join('[REDACTED]');
  }
  return text
    .replace(/Bearer\s+[^\s,;]+/gi, 'Bearer [REDACTED]')
    .replace(/https?:\/\/[^\s)]+/gi, value => {
      try { const url = new URL(value); return `${url.origin}${url.pathname}`; }
      catch { return '[URL]'; }
    })
    .replace(/[A-Za-z0-9_+/=-]{160,}/g, '[REDACTED_LONG_VALUE]')
    .slice(0, 500);
}

function safePath(request) {
  try {
    const url = new URL(request.url());
    if (url.origin !== ORIGIN) {
      const key = `cross-origin:${request.method().toUpperCase()}`;
      if (!errorsSeen.has(key)) {
        errorsSeen.add(key);
        outcome.errors.push({ kind: 'cross-origin.request', message: 'browser request escaped the fixed release origin' });
      }
      return '/[cross-origin]';
    }
    return url.pathname;
  } catch {
    return '/[invalid-url]';
  }
}

function countRequest(key) {
  outcome.request_counts[key] = (outcome.request_counts[key] ?? 0) + 1;
}

function finishRequest(request) {
  const key = active.get(request);
  if (!key) return;
  active.delete(request);
  pending.set(key, Math.max(0, (pending.get(key) ?? 1) - 1));
}

function capturePage(page) {
  page.on('request', request => {
    const pathname = safePath(request);
    if (!pathname.startsWith(API_PREFIX)) return;
    const method = request.method().toUpperCase();
    const key = `${method} ${pathname}`;
    countRequest(key);
    active.set(request, key);
    const inFlight = (pending.get(key) ?? 0) + 1;
    pending.set(key, inFlight);
    outcome.max_outstanding_by_interface[key] = Math.max(outcome.max_outstanding_by_interface[key] ?? 0, inFlight);
  });
  page.on('requestfinished', finishRequest);
  page.on('requestfailed', request => {
    finishRequest(request);
    const pathname = safePath(request);
    if (!pathname.startsWith(API_PREFIX) || request.failure()?.errorText === 'net::ERR_ABORTED') return;
    const key = `requestfailed:${request.method().toUpperCase()} ${pathname}`;
    if (errorsSeen.has(key)) return;
    errorsSeen.add(key);
    outcome.errors.push({ kind: key, message: 'PQC control request failed; response details omitted' });
  });
  page.on('console', message => {
    if (message.type() !== 'error') return;
    const value = sanitizedError(message.text());
    if (errorsSeen.has(value)) return;
    errorsSeen.add(value);
    outcome.errors.push({ kind: 'console.error', message: value });
  });
  page.on('pageerror', error => {
    const key = `pageerror:${error.name}`;
    if (errorsSeen.has(key)) return;
    errorsSeen.add(key);
    outcome.errors.push({ kind: 'pageerror', message: sanitizedError(error) });
  });
  page.on('response', response => {
    const pathname = safePath(response.request());
    if (!pathname.startsWith(API_PREFIX)) return;
    const httpStatus = response.status();
    responseChecks.push(response.json().then(body => {
      const code = typeof body?.code === 'string' && /^\d{4}$/.test(body.code) ? body.code : '[invalid]';
      if (httpStatus < 200 || httpStatus >= 300 || code !== '0000') {
        outcome.errors.push({ kind: 'control.response', message: `${response.request().method()} ${pathname} HTTP ${httpStatus} code ${code}` });
      }
      if (pathname === `${API_PREFIX}/capabilities` && httpStatus >= 200 && httpStatus < 300) {
        const payload = normalizeControl(httpStatus, body);
        if (!Array.isArray(payload?.algorithms) || !Array.isArray(payload?.tls_profiles)) throw new Error('capability shape invalid');
        capabilities = payload;
        capabilitiesResolve(payload);
      }
    }).catch(error => {
      if (pathname === `${API_PREFIX}/capabilities`) capabilitiesReject(error);
      outcome.errors.push({ kind: 'control.response', message: `${response.request().method()} ${pathname} HTTP ${httpStatus} invalid envelope` });
    }));
  });
}

async function privateJson(pathname, maximumBytes, expectedKeys) {
  if (!pathname || !path.isAbsolute(pathname)) throw new Error('fixed private JSON path is required');
  if (typeof constants.O_NOFOLLOW !== 'number') throw new Error('no-follow private file opening is unavailable');
  let handle;
  let value;
  try {
    handle = await open(pathname, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    const info = await handle.stat();
    if (!info.isFile() || info.nlink !== 1 || (info.mode & 0o777) !== 0o600 ||
        (typeof process.getuid === 'function' && info.uid !== process.getuid()) || info.size > maximumBytes) {
      throw new Error('private file identity, mode, or size is refused');
    }
    value = JSON.parse(await handle.readFile('utf8'));
  } catch {
    throw new Error('private JSON file identity or content is invalid');
  } finally {
    await handle?.close();
  }
  if (!value || typeof value !== 'object' || Array.isArray(value) ||
      Object.keys(value).sort().join('|') !== [...expectedKeys].sort().join('|')) {
    throw new Error('private JSON member set is invalid');
  }
  return value;
}

async function readActor() {
  const value = await privateJson(CREDENTIALS, 4096, ['schema_version', 'project_id', 'profile_id', 'username', 'password']);
  if (value.schema_version !== '1.0.0' || value.project_id !== PROJECT_ID || value.profile_id !== PROFILE_ID ||
      !['main', 'clean'].includes(value.profile_id) || typeof value.username !== 'string' || !/^[a-z0-9]{16}$/.test(value.username) ||
      typeof value.password !== 'string' || value.password.length < 32 || value.password.length > 128) {
    throw new Error('private actor identity shape is invalid');
  }
  return { username: value.username, password: value.password };
}

async function readDemoPlan() {
  const value = await privateJson(DEMO_PLAN, 16 * 1024, [
    'schema', 'dataset_seed_100', 'dataset_seed_1000', 'classical_algorithm', 'pqc_algorithm'
  ]);
  const validTriple = triple => triple && typeof triple === 'object' &&
    ['algorithm_id', 'parameter_set_id', 'implementation_id'].every(key =>
      typeof triple[key] === 'string' && /^[a-z0-9][a-z0-9._-]{0,63}$/.test(triple[key]));
  if (value.schema !== 'P10_OFFLINE_DEMO_PLAN_1' || !validTriple(value.classical_algorithm) || !validTriple(value.pqc_algorithm) ||
      !Number.isSafeInteger(value.dataset_seed_100) || value.dataset_seed_100 < 0 || value.dataset_seed_100 > 0xffffffff ||
      !Number.isSafeInteger(value.dataset_seed_1000) || value.dataset_seed_1000 < 0 || value.dataset_seed_1000 > 0xffffffff) {
    throw new Error('fixed demonstration plan is invalid');
  }
  return value;
}

async function realLogin(page) {
  await page.goto(`${ORIGIN}/login?redirect=/pqc/payment/workbench`, { waitUntil: 'domcontentloaded' });
  const form = page.locator('form').first();
  await form.waitFor({ state: 'visible' });
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await page.waitForURL(url => url.pathname !== '/login', { timeout: 30_000 });
  check(new URL(page.url()).pathname !== '/login', 'actual_login_form_completed');
}

async function openMenuPage(page, label, testId) {
  const target = page.getByText(label, { exact: true }).first();
  if (!(await target.isVisible())) {
    const parent = page.getByText('模拟付款实验', { exact: true }).first();
    if (await parent.isVisible()) await parent.click();
  }
  await target.waitFor({ state: 'visible', timeout: 20_000 });
  await target.click();
  await page.getByTestId(testId).waitFor({ state: 'visible', timeout: 20_000 });
  if (testId.startsWith('pqc-')) await waitCapabilities();
  return new URL(page.url()).pathname;
}

async function waitCapabilities() {
  if (capabilities) return capabilities;
  let timer;
  try {
    return await Promise.race([capabilitiesReady, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('actual capability GET did not complete')), 30_000);
    })]);
  } finally { clearTimeout(timer); }
}

function exactCapabilityTriple(configured, classification) {
  const matches = capabilities.algorithms.filter(row => {
    const value = row?.capability;
    return value?.available === true && value.algorithm_id === configured.algorithm_id &&
      value.parameter_set_id === configured.parameter_set_id && value.implementation_id === configured.implementation_id;
  });
  if (matches.length !== 1) throw new Error(`fixed ${classification} triple is not uniquely available in the real registry`);
  return { ...configured, label: `${configured.algorithm_id} / ${configured.parameter_set_id} / ${configured.implementation_id}` };
}

async function selectCapability(page, triple) {
  const control = page.getByTestId('pqc-payment-signature-selector');
  await control.click();
  let options = page.getByRole('option');
  await options.first().waitFor({ state: 'visible' });
  let texts = (await options.allTextContents()).map(text => text.replace(/\s+/g, ' ').trim());
  let matches = texts.flatMap((text, index) => text.startsWith(triple.label) && text.includes('· 可用') ? [index] : []);
  if (matches.length === 0) {
    await control.locator('input').fill(triple.label);
    await options.first().waitFor({ state: 'visible', timeout: 5_000 });
    texts = (await options.allTextContents()).map(text => text.replace(/\s+/g, ' ').trim());
    matches = texts.flatMap((text, index) => text.startsWith(triple.label) && text.includes('· 可用') ? [index] : []);
  }
  check(matches.length === 1, `registry_option_exactly_matches_${triple.algorithm_id}`);
  await options.nth(matches[0]).click();
}

async function selectConfiguration(page, configured, profileId) {
  const triple = exactCapabilityTriple(configured, configured.algorithm_id === 'ecdsa' ? 'classical' : 'post-quantum');
  await selectCapability(page, triple);
  const profile = capabilities.tls_profiles.find(item => item.id === profileId);
  if (!profile) throw new Error(`real capability response omitted fixed profile ${profileId}`);
  await page.getByTestId('pqc-payment-tls-profile-selector').click();
  await page.getByRole('option', {
    name: `${profile.id} · TLS ${profile.tls_version} / ${profile.expected_group}`,
    exact: true
  }).click();
  return { algorithm: { ...configured }, tls_profile_id: profile.id, expected_group: profile.expected_group };
}

async function selectDatasetCount(page, count, seed) {
  const label = count === 1000 ? '1,000 笔' : '100 笔';
  await page.getByTestId('pqc-payment-generation-count').getByText(label, { exact: true }).click();
  await page.getByTestId('pqc-payment-seed').locator('input').fill(String(seed));
  const generated = page.waitForResponse(response => response.request().method() === 'POST' &&
    safePath(response.request()) === `${API_PREFIX}/datasets/generate`, { timeout: 30_000 });
  await page.getByTestId('pqc-payment-generate').click();
  const response = await generated;
  if (response.status() < 200 || response.status() >= 300) throw new Error('real Dataset generation failed');
  const value = normalizeControl(response.status(), await response.json());
  if (!Array.isArray(value?.items) || value.items.length !== count || value.state !== 'DRAFT' || value.seed !== seed) {
    throw new Error('actual generated Dataset does not match the selected size and seed');
  }
  await page.getByTestId('pqc-payment-freeze').waitFor({ state: 'visible' });
  const frozenResponsePromise = page.waitForResponse(reply => reply.request().method() === 'POST' &&
    safePath(reply.request()) === `${API_PREFIX}/datasets/${value.dataset_id}/freeze`, { timeout: 30_000 });
  await page.getByTestId('pqc-payment-freeze').click();
  const frozenResponse = await frozenResponsePromise;
  if (frozenResponse.status() < 200 || frozenResponse.status() >= 300) throw new Error('real Dataset freeze failed');
  const frozen = normalizeControl(frozenResponse.status(), await frozenResponse.json());
  if (frozen.dataset_id !== value.dataset_id || frozen.state !== 'FROZEN' || !/^[0-9a-f]{64}$/.test(frozen.dataset_digest ?? '')) {
    throw new Error('actual frozen Dataset identity or digest is invalid');
  }
  outcome.dataset_ids.push(value.dataset_id);
  return { dataset_id: value.dataset_id, dataset_digest: frozen.dataset_digest, item_count: count, seed };
}

async function createRun(page, dataset, configuration, { tamper = false } = {}) {
  const selected = await selectConfiguration(page, configuration.algorithm, configuration.profile_id);
  if (tamper) {
    if (capabilities.demo_mode !== true) throw new Error('fixed tamper Run requires real DEMO_MODE capability');
    const checkbox = page.getByLabel('选择固定首笔金额增加一分的演示故障');
    await checkbox.check();
  }
  const postKey = `POST ${API_PREFIX}/runs`;
  const before = outcome.request_counts[postKey] ?? 0;
  const responsePromise = page.waitForResponse(response => response.request().method() === 'POST' &&
    safePath(response.request()) === `${API_PREFIX}/runs`, { timeout: 30_000 });
  await page.getByTestId('pqc-payment-start').click();
  const response = await responsePromise;
  if (response.status() < 200 || response.status() >= 300) throw new Error(`actual Run create HTTP ${response.status()}`);
  const value = normalizeControl(response.status(), await response.json());
  if (typeof value.run_id !== 'string' || value.dataset_id !== dataset.dataset_id) throw new Error('real Run create response differs from selected Dataset');
  const after = outcome.request_counts[postKey] ?? 0;
  check(after - before === 1, 'exactly_one_actual_create_POST_per_run');
  outcome.run_ids.push(value.run_id);
  if (tamper) await page.getByLabel('选择固定首笔金额增加一分的演示故障').uncheck();
  return { run_id: value.run_id, dataset_id: dataset.dataset_id, dataset_digest: dataset.dataset_digest,
    algorithm: selected.algorithm, tls_profile_id: selected.tls_profile_id,
    expected_group: selected.expected_group, tamper };
}

async function summaryCounts(page, runId) {
  await page.locator('.run-identity').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: 30_000 });
  const rows = await page.locator('.summary-card .metric-tile').evaluateAll(nodes => nodes.map(node => ({
    label: node.querySelector('span')?.textContent?.trim() ?? '',
    value: node.querySelector('strong')?.textContent?.trim() ?? ''
  })));
  const result = Object.fromEntries(rows.map(row => [row.label, row.value]));
  for (const label of ['指令已受理', '验签拒绝', '未发送', '结果待确认', '尚待处理']) {
    if (typeof result[label] !== 'string' || !/^[0-9][0-9,]*$/.test(result[label])) throw new Error(`UI count ${label} is absent`);
  }
  return result;
}

async function captureScreenshot(page, name) {
  if (!/^[a-z0-9-]+\.png$/.test(name)) throw new Error('screenshot name is not from the fixed allowlist');
  const user = actor?.username ? page.getByText(actor.username, { exact: true }) : page.locator('.__no-user-label__');
  const destination = path.join(OUTPUT, name);
  await page.screenshot({ path: destination, fullPage: false, animations: 'disabled', mask: [page.locator('input'), user] });
  outcome.screenshots.push(name);
}

async function waitTerminal(page, runId, timeoutMs = 2_700_000) {
  const state = page.getByTestId('pqc-current-run-state');
  const deadline = Date.now() + timeoutMs;
  let last = '';
  while (Date.now() < deadline) {
    last = (await state.textContent().catch(() => ''))?.trim() ?? '';
    const completed = [...TERMINAL.entries()].find(([label]) => last.includes(label));
    if (completed) return { label: completed[0], state: completed[1], ui_counts: await summaryCounts(page, runId) };
    await page.waitForTimeout(ACTIVE.has(last) ? 1_000 : 250);
  }
  throw new Error(`Run did not reach terminal state before its fixed deadline (${sanitizedError(last)})`);
}

function countValue(counts, label) { return Number(counts[label].replaceAll(',', '')); }

async function executeCreate(page) {
  await openMenuPage(page, '模拟付款工作台', 'pqc-payment-generation-count');
  const small = await selectDatasetCount(page, 100, demoPlan.dataset_seed_100);
  const tamperRun = await createRun(page, small, {
    algorithm: demoPlan.classical_algorithm, profile_id: 'tls-classical-v1'
  }, { tamper: true });
  const tamperTerminal = await waitTerminal(page, tamperRun.run_id);
  check(tamperTerminal.state === 'COMPLETED_WITH_REJECTIONS', 'fixed_tamper_Run_has_actual_rejection_terminal');
  check(countValue(tamperTerminal.ui_counts, '指令已受理') === 99 && countValue(tamperTerminal.ui_counts, '验签拒绝') === 1,
    'tamper_Run_UI_displays_99_accepted_and_1_rejected');
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible' });
  await captureScreenshot(page, 'tamper-100-terminal.png');

  const large = await selectDatasetCount(page, 1000, demoPlan.dataset_seed_1000);
  const classicalRun = await createRun(page, large, {
    algorithm: demoPlan.classical_algorithm, profile_id: 'tls-classical-v1'
  });
  const classicalTerminal = await waitTerminal(page, classicalRun.run_id);
  check(classicalTerminal.state === 'COMPLETED' && countValue(classicalTerminal.ui_counts, '指令已受理') === 1000,
    'classical_1000_Run_has_actual_successful_terminal_counts');
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible' });
  await captureScreenshot(page, 'classical-1000-terminal.png');

  const pqcRun = await createRun(page, large, {
    algorithm: demoPlan.pqc_algorithm, profile_id: 'tls-hybrid-v1'
  });
  const pqcTerminal = await waitTerminal(page, pqcRun.run_id);
  check(pqcTerminal.state === 'COMPLETED' && countValue(pqcTerminal.ui_counts, '指令已受理') === 1000,
    'hybrid_1000_Run_has_actual_successful_terminal_counts');
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible' });
  await captureScreenshot(page, 'hybrid-1000-terminal.png');

  const result = {
    tamper_100: { ...tamperRun, state: tamperTerminal.state, ui_counts: tamperTerminal.ui_counts },
    classical_1000: { ...classicalRun, state: classicalTerminal.state, ui_counts: classicalTerminal.ui_counts },
    hybrid_1000: { ...pqcRun, state: pqcTerminal.state, ui_counts: pqcTerminal.ui_counts },
    same_1000_dataset_id: large.dataset_id,
    same_1000_dataset_digest: large.dataset_digest,
    create_run_posts: outcome.request_counts[`POST ${API_PREFIX}/runs`] ?? 0
  };
  check(result.classical_1000.dataset_id === result.hybrid_1000.dataset_id &&
    result.classical_1000.dataset_digest === result.hybrid_1000.dataset_digest &&
    result.classical_1000.run_id !== result.hybrid_1000.run_id,
  'two_1000_runs_share_frozen_Dataset_but_have_distinct_Run_ids');
  check(result.create_run_posts === 3, 'three_actual_Runs_use_exactly_three_create_posts');
  await inspectDetailsAndHistory(page, result);
  outcome.demo = result;
}

async function inspectDetailsAndHistory(page, result) {
  const pathValue = await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
  await page.waitForFunction(ids => {
    const visible = [...document.querySelectorAll('[data-testid="pqc-run-comparison"] [data-testid="pqc-action-open-run"]')]
      .map(node => node.getAttribute('data-run-id'));
    return ids.every(id => visible.includes(id));
  }, [result.classical_1000.run_id, result.hybrid_1000.run_id], { timeout: 60_000 });
  const comparison = page.getByTestId('pqc-run-comparison');
  const comparisonText = (await comparison.textContent()) ?? '';
  check(comparisonText.includes('存在比较差异') || comparisonText.includes('组合变化'), 'actual_saved_history_comparison_is_visible');
  for (const [entry, expectedGroup] of [[result.classical_1000, 'X25519'], [result.hybrid_1000, 'X25519MLKEM768']]) {
    const open = comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${entry.run_id}"]`);
    await open.click();
    await page.locator('.run-id-line').filter({ hasText: entry.run_id }).waitFor({ state: 'visible', timeout: 30_000 });
    await page.getByTestId('pqc-view-mode').waitFor({ state: 'visible' });
    const mode = (await page.getByTestId('pqc-view-mode').textContent()) ?? '';
    check(mode.includes('历史'), `exact_Run_${entry.run_id}_opens_in_history_mode`);
    const binding = page.getByTestId('pqc-observation-binding');
    const group = page.getByTestId('pqc-actual-tls-group');
    const detailsDeadline = Date.now() + 60_000;
    while (Date.now() < detailsDeadline) {
      const bindText = (await binding.textContent()) ?? '';
      const groupText = (await group.textContent()) ?? '';
      if (bindText.includes(entry.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(bindText) && groupText.includes(expectedGroup)) break;
      await page.waitForTimeout(500);
    }
    const bindText = (await binding.textContent()) ?? '';
    const groupText = (await group.textContent()) ?? '';
    const certificate = (await page.getByTestId('pqc-certificate-evidence').textContent()) ?? '';
    check(bindText.includes(entry.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(bindText),
      `technical_observation_is_bound_to_exact_Run_packet_request_${entry.run_id}`);
    check(groupText.includes(expectedGroup), `actual_TLS_group_matches_packet_observation_${entry.run_id}`);
    check(certificate.includes('localhost') && certificate.includes('ECDSA P-256'), `public_certificate_facts_visible_${entry.run_id}`);
    await captureScreenshot(page, `history-${entry.run_id === result.classical_1000.run_id ? 'classical' : 'hybrid'}.png`);
  }
  outcome.demo.history_path = pathValue;
  outcome.demo.history_run_ids = [result.classical_1000.run_id, result.hybrid_1000.run_id];
}

async function priorDemoObservation() {
  const value = await privateJson(PRIOR_OBSERVATION, 256 * 1024, [
    'schema', 'phase', 'status', 'formal_pass', 'assertions', 'run_ids', 'dataset_ids', 'request_counts',
    'max_outstanding_by_interface', 'errors', 'screenshots', 'notes', 'playwright_version', 'demo'
  ]);
  if (value.schema !== 'P10_OFFLINE_BROWSER_OBSERVATION_1' || value.phase !== 'create' || value.status !== 'OBSERVED' ||
      value.formal_pass !== false || !Array.isArray(value.run_ids) || value.run_ids.length !== 3 || !value.demo) {
    throw new Error('prior create-phase browser observation is not a complete fixed demo result');
  }
  return value.demo;
}

async function executeRepeatQuery(page) {
  const prior = await priorDemoObservation();
  outcome.demo = prior;
  await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
  const postRunBefore = outcome.request_counts[`POST ${API_PREFIX}/runs`] ?? 0;
  const watched = [prior.classical_1000.run_id, prior.hybrid_1000.run_id];
  for (const runId of watched) {
    const comparison = page.getByTestId('pqc-run-comparison');
    await comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${runId}"]`).click();
    await page.locator('.run-id-line').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: 30_000 });
    const before = outcome.request_counts[`GET ${API_PREFIX}/runs/${runId}`] ?? 0;
    const refresh = page.waitForResponse(response => response.request().method() === 'GET' &&
      safePath(response.request()) === `${API_PREFIX}/runs/${runId}`, { timeout: 30_000 });
    await page.getByTestId('pqc-action-refresh').click();
    await refresh;
    const binding = page.getByTestId('pqc-observation-binding');
    await binding.waitFor({ state: 'visible' });
    const after = outcome.request_counts[`GET ${API_PREFIX}/runs/${runId}`] ?? 0;
    check(after > before, `same_Run_${runId}_was_read_again_through_dashboard_GET`);
    check((await page.getByTestId('pqc-view-mode').textContent())?.includes('历史'), `same_Run_${runId}_remains_history_view_after_GET_refresh`);
    const bound = (await binding.textContent()) ?? '';
    check(bound.includes(runId), `repeat_GET_keeps_technical_binding_on_${runId}`);
    if (!outcome.run_ids.includes(runId)) outcome.run_ids.push(runId);
  }
  check((outcome.request_counts[`POST ${API_PREFIX}/runs`] ?? 0) === postRunBefore,
    'repeat_query_phase_did_not_create_any_Run');
  check(Object.entries(outcome.request_counts).filter(([key]) => key.startsWith('POST ')).every(([key, count]) =>
    key === `POST ${API_PREFIX}/runs` ? count === 0 : false), 'repeat_query_phase_has_no_business_POST');
  outcome.repeat_query = { run_ids: watched, repeated_gets_only: true, new_run_posts: 0 };
}

async function verifyNoErrors() {
  await Promise.all(responseChecks);
  check(outcome.errors.length === 0, 'no_browser_console_page_or_control_API_errors', String(outcome.errors.length));
  check(Object.values(outcome.max_outstanding_by_interface).every(value => value <= 1), 'bounded_serial_control_requests');
}

async function writeOutcome() {
  await mkdir(OUTPUT, { recursive: true, mode: 0o700 });
  const target = path.join(OUTPUT, 'browser-observation.json');
  await writeFile(target, `${JSON.stringify(outcome, null, 2)}\n`, { mode: 0o600 });
  await chmod(target, 0o600);
  process.stdout.write(`${JSON.stringify({ status: outcome.status, phase: outcome.phase, assertions: outcome.assertions.length, output_file: target })}\n`);
}

async function main() {
  if (!ALLOWED_PHASES.has(PHASE)) throw new Error('fixed P10 demo phase is required');
  if (!['main', 'clean'].includes(PROFILE_ID)) throw new Error('fixed P10 profile id is required');
  if (!OUTPUT || !path.isAbsolute(OUTPUT)) throw new Error('private output directory is required');
  const library = process.env.PQFIN_P10_BROWSER_LIBRARY_PATH;
  if (!library || !path.isAbsolute(library)) throw new Error('locked private browser library path is required');
  actor = await readActor();
  demoPlan = await readDemoPlan();
  const version = require('@playwright/test/package.json').version;
  check(version === '1.59.1', 'locked_playwright_version', version);
  outcome.playwright_version = version;
  const browser = await chromium.launch({ headless: true, args: ['--no-proxy-server'], env: { ...process.env, LD_LIBRARY_PATH: library } });
  ownedBrowser = browser;
  try {
    const context = await browser.newContext({ viewport: VIEWPORT, locale: 'zh-CN' });
    const page = await context.newPage();
    activePage = page;
    page.setDefaultTimeout(20_000);
    capturePage(page);
    await realLogin(page);
    if (PHASE === 'create') await executeCreate(page);
    else await executeRepeatQuery(page);
    await verifyNoErrors();
    outcome.status = 'OBSERVED';
    await context.close();
  } finally {
    activePage = null;
    await browser.close();
    ownedBrowser = null;
  }
}

async function entry() {
  try { await main(); }
  catch (error) {
    outcome.status = 'ERROR';
    outcome.errors.push({ kind: 'driver', message: sanitizedError(error) });
    process.exitCode = 1;
  } finally {
    try { await writeOutcome(); }
    catch { process.stderr.write('Private P10 browser observation could not be written\n'); process.exitCode = 1; }
    actor = null;
    demoPlan = null;
  }
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) void entry();
