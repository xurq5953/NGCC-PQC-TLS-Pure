import { createSSRApp } from 'vue';
import { renderToString } from '@vue/server-renderer';
import {
  create as createNaiveUi,
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NDataTable,
  NEmpty,
  NInputNumber,
  NProgress,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NTag
} from 'naive-ui';
import type { ItemResult, Payment, TlsProfile, Uuid } from '@/service/pqc/generated/contracts';
import type { DatasetOverview, RunSummary, RunView } from '@/service/pqc/types';
import WorkbenchPanel from '@/views/pqc/payment/modules/workbench-panel.vue';

const RUN_ID = '11111111-1111-4111-8111-111111111111' as Uuid;
const DATASET_ID = '22222222-2222-4222-8222-222222222221' as Uuid;
const DIGEST = 'a'.repeat(64);

const NAIVE_COMPONENTS = [
  NAlert,
  NButton,
  NCard,
  NCheckbox,
  NDataTable,
  NEmpty,
  NInputNumber,
  NProgress,
  NRadioButton,
  NRadioGroup,
  NSelect,
  NTag
];

// These are explicit, synthetic G04 presentation inputs. They are not loaded
// from the P09 server and make no claim that a real Run executed.
function tlsProfile(): TlsProfile {
  const profileDigest = 'b'.repeat(64);
  return {
    ca_ref: 'fixture-ca',
    cipher_policy: 'TLS_AES_128_GCM_SHA256',
    connection_policy: 'fresh_per_packet',
    early_data: false,
    endpoint_ref: 'fixture-endpoint',
    expected_cert_public_key_type: 'ECDSA P-256',
    expected_group: 'X25519',
    http_version: '1.1',
    id: 'tls-classical-v1',
    schema_version: '1.0.0',
    server_name: 'localhost',
    session_resumption: false,
    source_build_evidence: {
      artifact_sha256: { curl: profileDigest, nginx: profileDigest, openssl: profileDigest },
      build_id: 'fixture-build',
      evidence_ref: 'fixture-evidence',
      evidence_sha256: profileDigest,
      source_commits: {
        curl: 'fixture',
        liboqs: 'fixture',
        nginx: 'fixture',
        openssl: 'fixture',
        oqs_provider: 'fixture'
      }
    },
    tls_version: '1.3',
    verify_hostname: true,
    verify_peer: true
  };
}

function summary(state: RunSummary['state']): RunSummary {
  const profile = tlsProfile();
  return {
    run_id: RUN_ID,
    dataset_id: DATASET_ID,
    dataset_digest: DIGEST,
    state,
    config: {
      algorithm: { algorithm_id: 'ml-dsa-65', implementation_id: 'ref', parameter_set_id: 'ml-dsa-65' },
      concurrency: 1,
      connect_timeout_s: 10,
      connection_policy: 'fresh_per_packet',
      dataset_digest: DIGEST,
      dataset_id: DATASET_ID,
      generator_version: 'g04-panel-fixture-v1',
      packet_size: 100,
      packet_timeout_s: 120,
      run_id: RUN_ID,
      run_timeout_s: 600,
      schema_version: '1.0.0',
      threads: 1,
      timing_policy: 'batch-monotonic-v1',
      tls_profile: profile,
      tls_profile_id: profile.id
    },
    counts: { accepted: 0, duplicate_attempts: 0, not_sent: 0, pending: 0, rejected: 0, total: 1, unknown: 1 },
    created_at: '2026-10-03T00:00:00Z',
    updated_at: '2026-10-03T00:00:01Z'
  };
}

function unknownItem(): ItemResult {
  return {
    duplicate: false,
    payload_digest: null,
    payment_id: 'pay-g04-unknown',
    reason_code: 'TLS_TRANSPORT_ERROR',
    state: 'UNKNOWN',
    valid: null
  };
}

function payment(): Payment {
  return {
    amount_fen: 2350,
    currency: 'CNY',
    payee_id: 'merchant-g04',
    payer_id: 'customer-g04',
    payment_id: 'pay-g04-unknown',
    purpose: 'synthetic G04 display fixture'
  };
}

function frozenDataset(): DatasetOverview {
  return {
    created_at: '2026-10-03T00:00:00Z',
    currency: 'CNY',
    dataset_digest: DIGEST,
    dataset_id: DATASET_ID,
    generator_version: 'g04-panel-fixture-v1',
    schema_version: '1.0.0',
    seed: 7,
    state: 'FROZEN'
  };
}

function runView(): RunView {
  return {
    summary: summary('RECOVERY_REQUIRED'),
    result: null,
    displayMode: 'history',
    items: [unknownItem()],
    events: [],
    acceptanceCurve: [],
    acceptanceCurveReasonCode: null,
    detailsPacketId: null,
    details: null
  };
}

async function renderPanel(overrides: Partial<Record<string, unknown>> = {}): Promise<string> {
  const props = {
    dataset: null,
    payments: [],
    total: null,
    page: 1,
    itemsReady: false,
    capabilities: [],
    profiles: [],
    runView: null,
    busy: false,
    refreshing: false,
    runLoading: false,
    error: null,
    demoAvailable: false,
    capabilityLoading: false,
    ...overrides
  };
  const app = createSSRApp(WorkbenchPanel, props as never);
  app.use(createNaiveUi({ components: NAIVE_COMPONENTS }));
  return renderToString(app);
}

describe('PQC workbench G04 display boundaries', () => {
  it('keeps a missing RunResult visibly uncollected and surfaces API errors without success wording', async () => {
    const html = await renderPanel({ error: 'CONTROL_API_ERROR · HTTP 502' });

    expect(html).toContain('CONTROL_API_ERROR · HTTP 502');
    expect(html).toContain('尚无运行结果');
    expect(html).toContain('未采集 · 暂无结果对象');
    expect(html).not.toContain('0 ms');
    expect(html).not.toContain('已完成');
  });

  it('renders UNKNOWN as awaiting confirmation in the payment row, not as accepted', async () => {
    const html = await renderPanel({
      dataset: frozenDataset(),
      payments: [payment()],
      total: 1,
      itemsReady: true,
      runView: runView()
    });
    const tableStart = html.indexOf('data-testid="pqc-payment-pagination-50"');
    expect(tableStart).toBeGreaterThanOrEqual(0);
    const tableHtml = html.slice(tableStart);

    const stateMarkup = html.match(/<h2\b[^>]*data-testid="pqc-current-run-state"[^>]*>([\s\S]*?)<\/h2>/)?.[1];
    expect(stateMarkup?.replace(/<[^>]*>/g, '').trim()).toBe('结果待确认');
    expect(tableHtml).toContain('结果待确认');
    expect(tableHtml).toContain('TLS_TRANSPORT_ERROR');
    expect(tableHtml).not.toContain('>指令已受理</span>');
    expect(tableHtml).not.toContain('>验签拒绝</span>');
    expect(html).toContain('未采集 · 暂无结果对象');
  });
});
