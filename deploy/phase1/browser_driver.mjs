#!/usr/bin/env node
/**
 * P10 offline demo driver. Derived from the actual P08 browser driver's
 * login, selectors, response observation, count, detail, and history helpers.
 * It performs no direct API calls, API mocking or request-body capture,
 * storage-state export, token injection, or test-result fabrication.
 *
 * This driver observes the fixed release stack; the separate P10 adapter
 * verifies its observations against committed rows and decides gate results.
 */
import { chromium } from '@playwright/test';
import { createHash } from 'node:crypto';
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
const MAX_PHASE_BUDGET_MS = 1_800_000;
const RUN_WAIT_TIMEOUT_MS = 900_000;
const CONTROL_DISPATCH_INTERVAL_MS = 900;
let DRIVER_DEADLINE_AT_NS = 0n;
let nextControlDispatchAtNs = 0n;
let controlDispatchQueue = Promise.resolve();
const TERMINAL = new Map([
  ['已完成', 'COMPLETED'],
  ['存在验签拒绝', 'COMPLETED_WITH_REJECTIONS'],
  ['运行失败', 'FAILED'],
  ['已取消', 'CANCELLED'],
  ['结果待确认', 'RECOVERY_REQUIRED']
]);
const ACTIVE = new Set(['排队中', '预检中', '准备中', '运行中', '整理结果中']);
const CONTROL_METHODS = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE']);
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const SHA256_PATTERN = /^[0-9a-f]{64}$/;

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
    'Real API requests are paced at 900ms intervals to respect the unchanged 100-per-60-second Guard budget; responses are not mocked.',
    'Outstanding interface counts begin at real route dispatch; idle waits also include requests still queued for dispatch.',
    'This is an observation input; a separate P10 adapter owns ORM assertions and gate decisions.'
  ]
};

const pending = new Map();
const active = new Map();
const dispatched = new Map();
const wirePending = new Map();
const finishedRequests = new WeakSet();
const errorsSeen = new Set();

function remainingDriverMs() {
  if (DRIVER_DEADLINE_AT_NS === 0n) return 0;
  return Math.max(0, Number(DRIVER_DEADLINE_AT_NS - process.hrtime.bigint()) / 1_000_000);
}

function boundedTimeoutMs(requested) {
  const remaining = remainingDriverMs();
  if (!Number.isFinite(requested) || requested <= 0 || remaining <= 0) {
    throw new Error('fixed whole-demo phase deadline expired before a bounded browser wait');
  }
  return Math.max(1, Math.floor(Math.min(requested, remaining)));
}

function waitForResponse(page, predicate, requestedTimeoutMs = 30_000) {
  const response = page.waitForResponse(predicate, { timeout: boundedTimeoutMs(requestedTimeoutMs) });
  // A later UI click can fail before the awaited response is consumed. Mark
  // the promise handled immediately so that error remains the real failure.
  void response.catch(() => {});
  return response;
}

async function waitButtonEnabled(page, testId, requestedTimeoutMs = 30_000) {
  await page.waitForFunction(id => {
    const element = document.querySelector(`[data-testid="${id}"]`);
    return element instanceof HTMLButtonElement && !element.disabled;
  }, testId, { timeout: boundedTimeoutMs(requestedTimeoutMs) });
}

async function waitControlIdle(page) {
  const deadline = process.hrtime.bigint() + BigInt(boundedTimeoutMs(30_000)) * 1_000_000n;
  let quietSince = null;
  while (process.hrtime.bigint() < deadline) {
    const now = process.hrtime.bigint();
    if (active.size === 0) {
      quietSince ??= now;
      if (now - quietSince >= 500_000_000n) return;
    } else quietSince = null;
    await page.waitForTimeout(boundedTimeoutMs(100));
  }
  throw new Error('real control requests did not become idle before a history transition');
}

function visibleSelectOptions(page) {
  return page.locator('.n-base-select-menu:visible .n-base-select-option');
}

function recordOriginViolation(rawUrl) {
  let origin = '[invalid-origin]';
  try { origin = new URL(rawUrl).origin; } catch { /* keep bounded invalid marker */ }
  const key = `security.origin_violation:${origin}`;
  if (errorsSeen.has(key)) return;
  errorsSeen.add(key);
  outcome.errors.push({
    kind: 'security.origin_violation',
    message: `blocked browser connection outside the fixed local origin (${origin})`
  });
}

async function installOfflineRoutes(context) {
  await context.route('**/*', async route => {
    const request = route.request();
    const rawUrl = request.url();
    let url;
    try { url = new URL(rawUrl); } catch {
      recordOriginViolation(rawUrl);
      await route.abort('blockedbyclient');
      return;
    }

    if ((url.protocol === 'http:' || url.protocol === 'https:') && url.origin === ORIGIN) {
      if (url.pathname.startsWith('/api/')) await paceControlDispatch();
      if (finishedRequests.has(request)) return;
      trackDispatchedRequest(request);
      await route.continue();
      return;
    }

    if ((url.protocol === 'data:' || url.protocol === 'blob:') && !request.isNavigationRequest()) {
      try {
        if (new URL(request.frame().url()).origin === ORIGIN) {
          await route.continue();
          return;
        }
      } catch { /* detached or non-page resources are refused below */ }
    }

    recordOriginViolation(rawUrl);
    await route.abort('blockedbyclient');
  });

  await context.routeWebSocket('**/*', socket => {
    const rawUrl = socket.url();
    let url;
    try { url = new URL(rawUrl); } catch {
      recordOriginViolation(rawUrl);
      socket.close({ code: 1008, reason: 'external origins disabled' });
      return;
    }
    if (url.origin !== 'ws://127.0.0.1:19528') {
      recordOriginViolation(rawUrl);
      socket.close({ code: 1008, reason: 'external origins disabled' });
      return;
    }
    const server = socket.connectToServer();
    socket.onMessage(message => server.send(message));
    server.onMessage(message => socket.send(message));
  });
}

async function paceControlDispatch() {
  const dispatched = controlDispatchQueue.then(async () => {
    const delayMs = Math.max(0, Number(nextControlDispatchAtNs - process.hrtime.bigint()) / 1_000_000);
    if (remainingDriverMs() <= delayMs) throw new Error('fixed browser deadline expired before a real API dispatch');
    if (delayMs > 0) await new Promise(resolve => setTimeout(resolve, Math.ceil(delayMs)));
    nextControlDispatchAtNs = process.hrtime.bigint() + BigInt(CONTROL_DISPATCH_INTERVAL_MS) * 1_000_000n;
  });
  controlDispatchQueue = dispatched.catch(() => {});
  await dispatched;
}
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

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(',')}]`;
  if (value && typeof value === 'object') {
    return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(',')}}`;
  }
  const encoded = JSON.stringify(value);
  return typeof value === 'string'
    ? encoded.replace(/[^\x00-\x7f]/g, character => `\\u${character.charCodeAt(0).toString(16).padStart(4, '0')}`)
    : encoded;
}

function sha256Canonical(value) {
  return createHash('sha256').update(stableJson(value), 'utf8').digest('hex');
}

function domFact(raw, { boolean = false } = {}) {
  const valueText = typeof raw?.value === 'string' ? raw.value.replace(/\s+/g, ' ').trim() : '';
  let value = null;
  if (boolean && valueText === '是') value = true;
  else if (boolean && valueText === '否') value = false;
  else if (!boolean && valueText && !['未采集', '尚未匹配', '原因未提供'].includes(valueText)) value = valueText;
  const reasonText = typeof raw?.reason === 'string' ? raw.reason.replace(/\s+/g, ' ').trim() : '';
  const reason = value === null ? (reasonText || valueText || null) : null;
  return { value, state: value === null ? 'UNKNOWN' : 'OBSERVED', reason };
}

async function publicTechnicalDetails(page, entry, expectedGroup) {
  const dom = await page.getByTestId('pqc-processing-chain').evaluate(root => {
    const normalize = value => (value ?? '').replace(/\s+/g, ' ').trim();
    const grid = element => [...(element?.querySelectorAll('.detail-item') ?? [])].map(item => ({
      label: normalize(item.querySelector('span')?.textContent),
      value: normalize(item.querySelector('strong')?.textContent),
      reason: normalize(item.querySelector('small')?.textContent)
    }));
    const refsRoot = root.querySelector('[data-testid="pqc-observation-evidence-refs"]');
    const evidence_refs = [...(refsRoot?.querySelectorAll('.evidence-row') ?? [])].map(row => ({
      label: normalize(row.querySelector('span')?.textContent),
      sha256: normalize(row.querySelector('code')?.textContent)
    }));
    return {
      binding: normalize(root.querySelector('[data-testid="pqc-observation-binding"]')?.textContent),
      tls_fields: grid(root.querySelector('.details-section > .details-grid')),
      certificate_fields: grid(root.querySelector('[data-testid="pqc-certificate-evidence"] .details-grid')),
      evidence_refs
    };
  });
  const bindingMatch = /^观测范围：单个付款包\s*Run\s+([0-9a-f-]{36})\s*·\s*packet\s+([0-9a-f-]{36})\s*·\s*request\s+([0-9a-f-]{36})$/.exec(dom.binding);
  if (!bindingMatch || bindingMatch[1] !== entry.run_id ||
      !UUID_PATTERN.test(bindingMatch[1]) || !UUID_PATTERN.test(bindingMatch[2]) || !UUID_PATTERN.test(bindingMatch[3])) {
    throw new Error('visible technical observation is not bound to one exact Run, packet, and request');
  }

  function field(rows, label) {
    const matches = rows.filter(row => row.label === label);
    if (matches.length !== 1 || typeof matches[0].value !== 'string') {
      throw new Error('visible technical detail field is missing or duplicated');
    }
    return matches[0];
  }

  const tlsVersionCipher = field(dom.tls_fields, '实际 TLS 版本 / 密码套件');
  const splitVersionCipher = tlsVersionCipher.value.split(' / ');
  const certificateLabels = {
    server_name: '服务器名称',
    public_key_type: '证书公钥类型',
    issuer_signature_algorithm: '证书签发签名算法',
    handshake_certificate_verify_algorithm: '握手 CertificateVerify 算法',
    server_certificate_der_sha256: '服务器证书 DER SHA-256',
    ca_certificate_der_sha256: 'CA 证书 DER SHA-256',
    same_chain_for_both_profiles: '两种 Profile 使用同一证书链'
  };
  const refs = dom.evidence_refs.map(row => {
    const separator = row.label.indexOf(' · ');
    const kind = separator > 0 ? row.label.slice(0, separator) : '';
    const controlled_ref = separator > 0 ? row.label.slice(separator + 3) : '';
    if (!/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/.test(kind) ||
        !/^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/.test(controlled_ref) || controlled_ref.includes('..') ||
        !SHA256_PATTERN.test(row.sha256)) {
      throw new Error('visible observation evidence reference is not a fixed public identifier');
    }
    return { kind, controlled_ref, sha256: row.sha256 };
  });
  const tlsFacts = {
    actual_implementation: domFact(field(dom.tls_fields, '实际实现')),
    requested_tls_profile: domFact(field(dom.tls_fields, 'TLS Profile（请求）')),
    gateway_tls_profile: domFact(field(dom.tls_fields, 'TLS Profile（网关观测）')),
    actual_group: domFact(field(dom.tls_fields, 'TLS 实际协商组')),
    tls_version: domFact({ value: splitVersionCipher.length === 2 ? splitVersionCipher[0] : '', reason: tlsVersionCipher.reason }),
    cipher: domFact({ value: splitVersionCipher.length === 2 ? splitVersionCipher[1] : '', reason: tlsVersionCipher.reason }),
    expected_group: domFact(field(dom.tls_fields, 'Profile 预期协商组'))
  };
  const certificateFacts = Object.fromEntries(Object.entries(certificateLabels).map(([key, label]) => {
    const raw = field(dom.certificate_fields, label);
    return [key, domFact(raw, { boolean: key === 'same_chain_for_both_profiles' })];
  }));
  const tlsProfile = tlsFacts.requested_tls_profile.value;
  if (tlsProfile !== entry.tls_profile_id || tlsFacts.actual_group.value !== expectedGroup ||
      !['tls-classical-v1', 'tls-hybrid-v1'].includes(tlsProfile) ||
      tlsFacts.expected_group.value !== entry.expected_group ||
      (tlsFacts.gateway_tls_profile.value !== null && tlsFacts.gateway_tls_profile.value !== tlsProfile)) {
    throw new Error('visible technical details differ from the selected Run or actual TLS group');
  }
  const record = {
    source: 'visible_dashboard_DOM',
    run_id: bindingMatch[1],
    packet_id: bindingMatch[2],
    request_id: bindingMatch[3],
    tls_profile_id: tlsProfile,
    tls_facts: tlsFacts,
    certificate_public_facts: certificateFacts,
    evidence_refs: refs
  };
  record.dom_sha256 = sha256Canonical(record);
  return record;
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
  finishedRequests.add(request);
  const key = active.get(request);
  if (key) {
    active.delete(request);
    pending.set(key, Math.max(0, (pending.get(key) ?? 1) - 1));
  }
  const wireKey = dispatched.get(request);
  if (wireKey) {
    dispatched.delete(request);
    wirePending.set(wireKey, Math.max(0, (wirePending.get(wireKey) ?? 1) - 1));
  }
}

function trackDispatchedRequest(request) {
  const pathname = safePath(request);
  if (!pathname.startsWith(API_PREFIX) || dispatched.has(request) || finishedRequests.has(request)) return;
  const key = `${request.method().toUpperCase()} ${pathname}`;
  dispatched.set(request, key);
  const inFlight = (wirePending.get(key) ?? 0) + 1;
  wirePending.set(key, inFlight);
  outcome.max_outstanding_by_interface[key] = Math.max(outcome.max_outstanding_by_interface[key] ?? 0, inFlight);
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
  await page.goto(`${ORIGIN}/login?redirect=/pqc/payment/workbench`, {
    waitUntil: 'domcontentloaded', timeout: boundedTimeoutMs(30_000)
  });
  const form = page.locator('form').first();
  await form.waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  await form.locator('input:not([type="password"])').first().fill(actor.username);
  await form.locator('input[type="password"]').fill(actor.password);
  await form.getByRole('button', { name: /确认|确定/ }).first().click();
  await page.waitForURL(url => url.pathname !== '/login', { timeout: boundedTimeoutMs(30_000) });
  check(new URL(page.url()).pathname !== '/login', 'actual_login_form_completed');
}

async function openMenuPage(page, label, testId) {
  const target = page.getByText(label, { exact: true }).first();
  if (!(await target.isVisible())) {
    const parent = page.getByText('模拟付款实验', { exact: true }).first();
    if (await parent.isVisible()) await parent.click();
  }
  await target.waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  await target.click();
  await page.getByTestId(testId).waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  if (testId.startsWith('pqc-')) await waitCapabilities();
  return new URL(page.url()).pathname;
}

async function waitCapabilities() {
  if (capabilities) return capabilities;
  let timer;
  try {
    return await Promise.race([capabilitiesReady, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('actual capability GET did not complete')), boundedTimeoutMs(30_000));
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
  const options = visibleSelectOptions(page);
  await options.first().waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  const matchingOptions = async () => await options.evaluateAll(nodes => nodes.map((node, index) => ({
    index,
    text: (node.textContent ?? '').replace(/\s+/g, ' ').trim(),
    disabled: node.classList.contains('n-base-select-option--disabled') || node.getAttribute('aria-disabled') === 'true'
  })));
  let rows = await matchingOptions();
  let matches = rows.flatMap(row => !row.disabled && row.text.startsWith(triple.label) && row.text.includes('· 可用') ? [row.index] : []);
  if (matches.length === 0) {
    await control.locator('input').fill(triple.label);
    await options.first().waitFor({ state: 'visible', timeout: boundedTimeoutMs(5_000) });
    rows = await matchingOptions();
    matches = rows.flatMap(row => !row.disabled && row.text.startsWith(triple.label) && row.text.includes('· 可用') ? [row.index] : []);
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
  const tlsLabel = `${profile.id} · TLS ${profile.tls_version} / ${profile.expected_group}`;
  const options = visibleSelectOptions(page);
  await options.first().waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  const tlsMatches = await options.evaluateAll((nodes, expected) => nodes.flatMap((node, index) =>
    (node.textContent ?? '').replace(/\s+/g, ' ').trim() === expected &&
      !node.classList.contains('n-base-select-option--disabled') && node.getAttribute('aria-disabled') !== 'true' ? [index] : []
  ), tlsLabel);
  if (tlsMatches.length !== 1) throw new Error('fixed TLS profile is not one available real Select option');
  await options.nth(tlsMatches[0]).click();
  return { algorithm: { ...configured }, tls_profile_id: profile.id, expected_group: profile.expected_group };
}

async function selectDatasetCount(page, count, seed) {
  const label = count === 1000 ? '1,000 笔' : '100 笔';
  await page.getByTestId('pqc-payment-generation-count').getByText(label, { exact: true }).click();
  const seedInput = page.getByTestId('pqc-payment-seed').locator('input');
  await seedInput.fill(String(seed));
  await seedInput.press('Tab');
  await waitButtonEnabled(page, 'pqc-payment-generate');
  const generated = waitForResponse(page, response => response.request().method() === 'POST' &&
    safePath(response.request()) === `${API_PREFIX}/datasets/generate`);
  await page.getByTestId('pqc-payment-generate').click();
  const response = await generated;
  if (response.status() < 200 || response.status() >= 300) throw new Error('real Dataset generation failed');
  const value = normalizeControl(response.status(), await response.json());
  if (!Array.isArray(value?.items) || value.items.length !== count || value.state !== 'DRAFT' || value.seed !== seed) {
    throw new Error('actual generated Dataset does not match the selected size and seed');
  }
  await page.getByTestId('pqc-payment-freeze').waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  await waitButtonEnabled(page, 'pqc-payment-freeze');
  const frozenResponsePromise = waitForResponse(page, reply => reply.request().method() === 'POST' &&
    safePath(reply.request()) === `${API_PREFIX}/datasets/${value.dataset_id}/freeze`);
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
    const checkbox = page.getByRole('checkbox', { name: '选择固定故障', exact: true });
    await checkbox.check();
  }
  const postKey = `POST ${API_PREFIX}/runs`;
  const before = outcome.request_counts[postKey] ?? 0;
  const responsePromise = waitForResponse(page, response => response.request().method() === 'POST' &&
    safePath(response.request()) === `${API_PREFIX}/runs`);
  await page.getByTestId('pqc-payment-start').click();
  const response = await responsePromise;
  if (response.status() < 200 || response.status() >= 300) throw new Error(`actual Run create HTTP ${response.status()}`);
  const value = normalizeControl(response.status(), await response.json());
  if (typeof value.run_id !== 'string' || value.dataset_id !== dataset.dataset_id) throw new Error('real Run create response differs from selected Dataset');
  const after = outcome.request_counts[postKey] ?? 0;
  check(after - before === 1, 'exactly_one_actual_create_POST_per_run');
  outcome.run_ids.push(value.run_id);
  return { run_id: value.run_id, dataset_id: dataset.dataset_id, dataset_digest: dataset.dataset_digest,
    algorithm: selected.algorithm, tls_profile_id: selected.tls_profile_id,
    expected_group: selected.expected_group, tamper };
}

async function summaryCounts(page, runId) {
  await page.locator('.run-identity').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: boundedTimeoutMs(30_000) });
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
  await page.screenshot({ path: destination, fullPage: false, animations: 'disabled', timeout: boundedTimeoutMs(30_000), mask: [page.locator('input'), user] });
  outcome.screenshots.push(name);
}

async function waitTerminal(page, runId, timeoutMs = Math.min(RUN_WAIT_TIMEOUT_MS, remainingDriverMs())) {
  timeoutMs = Math.min(timeoutMs, RUN_WAIT_TIMEOUT_MS, remainingDriverMs());
  if (timeoutMs <= 0) throw new Error('fixed whole-driver deadline expired before Run terminal observation');
  const state = page.getByTestId('pqc-current-run-state');
  const deadline = process.hrtime.bigint() + BigInt(Math.floor(timeoutMs * 1_000_000));
  let last = '';
  while (process.hrtime.bigint() < deadline) {
    last = (await state.textContent().catch(() => ''))?.trim() ?? '';
    const completed = [...TERMINAL.entries()].find(([label]) => last.includes(label));
    if (completed) return { label: completed[0], state: completed[1], ui_counts: await summaryCounts(page, runId) };
    await page.waitForTimeout(boundedTimeoutMs(ACTIVE.has(last) ? 1_000 : 250));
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
  await page.getByRole('checkbox', { name: '选择固定故障', exact: true }).uncheck();
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  await captureScreenshot(page, 'tamper-100-terminal.png');

  const large = await selectDatasetCount(page, 1000, demoPlan.dataset_seed_1000);
  const classicalRun = await createRun(page, large, {
    algorithm: demoPlan.classical_algorithm, profile_id: 'tls-classical-v1'
  });
  const classicalTerminal = await waitTerminal(page, classicalRun.run_id);
  check(classicalTerminal.state === 'COMPLETED' && countValue(classicalTerminal.ui_counts, '指令已受理') === 1000,
    'classical_1000_Run_has_actual_successful_terminal_counts');
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
  await captureScreenshot(page, 'classical-1000-terminal.png');

  const pqcRun = await createRun(page, large, {
    algorithm: demoPlan.pqc_algorithm, profile_id: 'tls-hybrid-v1'
  });
  const pqcTerminal = await waitTerminal(page, pqcRun.run_id);
  check(pqcTerminal.state === 'COMPLETED' && countValue(pqcTerminal.ui_counts, '指令已受理') === 1000,
    'hybrid_1000_Run_has_actual_successful_terminal_counts');
  await page.getByTestId('pqc-technical-details').waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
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
  outcome.demo = result;
  await inspectDetailsAndHistory(page, result);
}

async function inspectDetailsAndHistory(page, result) {
  await waitControlIdle(page);
  const pathValue = await openMenuPage(page, '实验驾驶舱', 'pqc-cockpit');
  await page.waitForFunction(ids => {
    const visible = [...document.querySelectorAll('[data-testid="pqc-run-comparison"] [data-testid="pqc-action-open-run"]')]
      .map(node => node.getAttribute('data-run-id'));
    return ids.every(id => visible.includes(id));
  }, [result.classical_1000.run_id, result.hybrid_1000.run_id], { timeout: boundedTimeoutMs(60_000) });
  const comparison = page.getByTestId('pqc-run-comparison');
  const comparisonText = (await comparison.textContent()) ?? '';
  check(comparisonText.includes('存在比较差异') || comparisonText.includes('组合变化'), 'actual_saved_history_comparison_is_visible');
  const publicDetails = [];
  for (const [entry, expectedGroup] of [[result.classical_1000, 'X25519'], [result.hybrid_1000, 'X25519MLKEM768']]) {
    await waitControlIdle(page);
    const open = comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${entry.run_id}"]`);
    await open.click();
    await page.locator('.run-id-line').filter({ hasText: entry.run_id }).waitFor({ state: 'visible', timeout: boundedTimeoutMs(30_000) });
    await page.getByTestId('pqc-view-mode').waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
    const mode = (await page.getByTestId('pqc-view-mode').textContent()) ?? '';
    check(mode.includes('历史'), `exact_Run_${entry.run_id}_opens_in_history_mode`);
    const binding = page.getByTestId('pqc-observation-binding');
    const group = page.getByTestId('pqc-actual-tls-group');
    const detailsDeadline = process.hrtime.bigint() + BigInt(boundedTimeoutMs(60_000)) * 1_000_000n;
    while (process.hrtime.bigint() < detailsDeadline) {
      const bindText = (await binding.textContent()) ?? '';
      const groupText = (await group.textContent()) ?? '';
      if (bindText.includes(entry.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(bindText) && groupText.includes(expectedGroup)) break;
      await page.waitForTimeout(boundedTimeoutMs(500));
    }
    const bindText = (await binding.textContent()) ?? '';
    const groupText = (await group.textContent()) ?? '';
    check(bindText.includes(entry.run_id) && /packet\s+\S+\s+·\s+request\s+\S+/i.test(bindText),
      `technical_observation_is_bound_to_exact_Run_packet_request_${entry.run_id}`);
    check(groupText.includes(expectedGroup), `actual_TLS_group_matches_packet_observation_${entry.run_id}`);
    const details = await publicTechnicalDetails(page, entry, expectedGroup);
    check(details.run_id === entry.run_id && details.packet_id && details.request_id &&
      details.source === 'visible_dashboard_DOM' && SHA256_PATTERN.test(details.dom_sha256),
    `public_technical_details_are_DOM_bound_to_exact_Run_packet_request_${entry.run_id}`);
    check(Object.keys(details.certificate_public_facts).length === 7 &&
      Object.values(details.certificate_public_facts).every(value => value.state === 'OBSERVED' ||
        (value.state === 'UNKNOWN' && value.value === null)),
    `public_certificate_facts_preserve_observed_and_UNKNOWN_states_${entry.run_id}`);
    publicDetails.push(details);
    await captureScreenshot(page, `history-${entry.run_id === result.classical_1000.run_id ? 'classical' : 'hybrid'}.png`);
    await waitControlIdle(page);
  }
  check(publicDetails.length === 2 && publicDetails[0].run_id === result.classical_1000.run_id &&
    publicDetails[1].run_id === result.hybrid_1000.run_id,
  'only_the_two_exact_classical_and_hybrid_history_Runs_have_UI_technical_details');
  outcome.demo.public_technical_details = publicDetails;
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
  await waitControlIdle(page);
  const postRunBefore = outcome.request_counts[`POST ${API_PREFIX}/runs`] ?? 0;
  const watched = [prior.classical_1000.run_id, prior.hybrid_1000.run_id];
  const refreshedDetails = [];
  for (const [index, runId] of watched.entries()) {
    const comparison = page.getByTestId('pqc-run-comparison');
    await comparison.locator(`[data-testid="pqc-action-open-run"][data-run-id="${runId}"]`).click();
    await page.locator('.run-id-line').filter({ hasText: runId }).waitFor({ state: 'visible', timeout: boundedTimeoutMs(30_000) });
    await waitControlIdle(page);
    const before = outcome.request_counts[`GET ${API_PREFIX}/runs/${runId}/result`] ?? 0;
    const refresh = waitForResponse(page, response => response.request().method() === 'GET' &&
      safePath(response.request()) === `${API_PREFIX}/runs/${runId}/result`);
    await page.getByTestId('pqc-action-refresh').click();
    await refresh;
    await waitControlIdle(page);
    const binding = page.getByTestId('pqc-observation-binding');
    await binding.waitFor({ state: 'visible', timeout: boundedTimeoutMs(20_000) });
    const after = outcome.request_counts[`GET ${API_PREFIX}/runs/${runId}/result`] ?? 0;
    check(after > before, `same_Run_${runId}_committed_result_was_read_again_through_dashboard_GET`);
    check((await page.getByTestId('pqc-view-mode').textContent())?.includes('历史'), `same_Run_${runId}_remains_history_view_after_GET_refresh`);
    const bound = (await binding.textContent()) ?? '';
    check(bound.includes(runId), `repeat_GET_keeps_technical_binding_on_${runId}`);
    const entry = index === 0 ? prior.classical_1000 : prior.hybrid_1000;
    const expectedGroup = index === 0 ? 'X25519' : 'X25519MLKEM768';
    const refreshed = await publicTechnicalDetails(page, entry, expectedGroup);
    const original = prior.public_technical_details?.[index];
    check(original && stableJson(refreshed) === stableJson(original),
      `repeat_GET_preserves_exact_DOM_technical_observation_${runId}`);
    refreshedDetails.push(refreshed);
    if (!outcome.run_ids.includes(runId)) outcome.run_ids.push(runId);
    await waitControlIdle(page);
  }
  check((outcome.request_counts[`POST ${API_PREFIX}/runs`] ?? 0) === postRunBefore,
    'repeat_query_phase_did_not_create_any_Run');
  check(Object.entries(outcome.request_counts).filter(([key]) => key.startsWith('POST ')).every(([key, count]) =>
    key === `POST ${API_PREFIX}/runs` ? count === 0 : false), 'repeat_query_phase_has_no_business_POST');
  outcome.demo.public_technical_details = refreshedDetails;
  outcome.repeat_query = { run_ids: watched, repeat_gets_read_only: true, new_run_posts: 0 };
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
  const phaseBudgetValue = process.env.PQFIN_P10_PHASE_BUDGET_MS ?? '';
  if (!/^[0-9]{1,7}$/.test(phaseBudgetValue)) throw new Error('fixed browser phase budget is invalid');
  const phaseBudgetMs = Number(phaseBudgetValue);
  if (!Number.isSafeInteger(phaseBudgetMs) || phaseBudgetMs <= 0 || phaseBudgetMs > MAX_PHASE_BUDGET_MS) {
    throw new Error('fixed browser phase budget is outside its hard bound');
  }
  DRIVER_DEADLINE_AT_NS = process.hrtime.bigint() + BigInt(phaseBudgetMs) * 1_000_000n;
  const library = process.env.PQFIN_P10_BROWSER_LIBRARY_PATH;
  if (!library || !path.isAbsolute(library)) throw new Error('locked private browser library path is required');
  const fontConfig = process.env.PQFIN_P10_FONT_CONFIG;
  if (!fontConfig || !path.isAbsolute(fontConfig)) throw new Error('fixed Chromium font reference is required');
  actor = await readActor();
  demoPlan = await readDemoPlan();
  const version = require('@playwright/test/package.json').version;
  check(version === '1.59.1', 'locked_playwright_version', version);
  outcome.playwright_version = version;
  const launchBudget = remainingDriverMs();
  if (launchBudget <= 0) throw new Error('fixed whole-driver deadline expired before Chromium launch');
  const browserEnvironment = { ...process.env };
  delete browserEnvironment.PQFIN_P10_FONT_CONFIG;
  delete browserEnvironment.PQFIN_P10_PHASE_BUDGET_MS;
  const browser = await chromium.launch({
    headless: true,
    timeout: boundedTimeoutMs(30_000),
    args: ['--no-proxy-server'],
    env: { ...browserEnvironment, LD_LIBRARY_PATH: library, FONTCONFIG_FILE: fontConfig }
  });
  ownedBrowser = browser;
  let deadlineTimer;
  try {
    const workflow = (async () => {
      const context = await browser.newContext({ viewport: VIEWPORT, locale: 'zh-CN', serviceWorkers: 'block' });
      await installOfflineRoutes(context);
      const page = await context.newPage();
      activePage = page;
      page.setDefaultTimeout(boundedTimeoutMs(20_000));
      page.setDefaultNavigationTimeout(boundedTimeoutMs(20_000));
      capturePage(page);
      await realLogin(page);
      if (PHASE === 'create') await executeCreate(page);
      else await executeRepeatQuery(page);
      await verifyNoErrors();
      outcome.status = 'OBSERVED';
      await context.close();
    })();
    const remaining = remainingDriverMs();
    if (remaining <= 0) throw new Error('fixed whole-driver deadline expired before browser workflow');
    const deadline = new Promise((_, reject) => {
      deadlineTimer = setTimeout(() => reject(new Error('fixed whole-driver deadline expired')), remaining);
    });
    await Promise.race([workflow, deadline]);
  } finally {
    if (deadlineTimer) clearTimeout(deadlineTimer);
    activePage = null;
    let closeTimer;
    try {
      const close = browser.close();
      void close.catch(() => {});
      await Promise.race([close, new Promise((_, reject) => {
        closeTimer = setTimeout(() => reject(new Error('owned Chromium did not close inside its phase cleanup reserve')), 15_000);
      })]);
    } finally {
      if (closeTimer) clearTimeout(closeTimer);
      ownedBrowser = null;
    }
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
