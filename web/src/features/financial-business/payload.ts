/** Application payloads only. Nothing in this module configures TLS or execution. */
export type Scene = 'payment' | 'clearing' | 'risk';
export const fixedWorkloads = {
  payment: {
    id: 'payment-batch-v1',
    item_count: 100,
    item_bytes: 1024,
    request_count: 1,
    pool_size: 1,
    items_per_request: 100,
    connection: '1 条新 TLS 连接'
  },
  clearing: {
    id: 'clearing-exchange-v1',
    item_count: 1000,
    item_bytes: 2048,
    request_count: 10,
    pool_size: 1,
    items_per_request: 100,
    connection: '同一条 TLS 长连接'
  },
  risk: {
    id: 'risk-query-v1',
    item_count: 2000,
    item_bytes: 512,
    request_count: 2000,
    pool_size: 8,
    items_per_request: 1,
    connection: '固定 8 条 TLS 长连接'
  }
} as const;
export const workloadById = (id?: string) => Object.values(fixedWorkloads).find(profile => profile.id === id);
export interface BusinessDraft {
  name: string;
  template: string;
  origin: string;
  channel: string;
  granularity: number;
  bytes: number;
  seed: number;
}
interface SceneConfig {
  title: string;
  subtitle: string;
  index: string;
  badge: string;
  name: string;
  mode: string;
  payload: string;
  identity: string;
  from: string;
  to: string;
  originLabel: string;
  origin: string;
  channelLabel: string;
  channels: string[];
  templates: [string, string][];
  granularities: number[];
  granularity: number;
  bytes: number;
  hint: string;
  unit: string;
}
export const scenes: Record<Scene, SceneConfig> = {
  payment: {
    title: '企业支付',
    subtitle: '付款指令与批次明细',
    index: 'PAYMENTS / 01',
    badge: '结构化交易',
    name: '企业供应商付款样本',
    mode: '企业端批量提交 → 银行服务端',
    payload: '指令编号、收付款方、金额与用途',
    identity: '企业操作主体 → 银行接入服务',
    from: '企业操作主体',
    to: '银行接入服务',
    originLabel: '付款企业',
    origin: '示例智造集团',
    channelLabel: '业务通道',
    channels: ['银企直联通道', '企业网银通道'],
    templates: [
      ['supplier', '供应商付款'],
      ['salary', '员工代发'],
      ['transfer', '集团资金调拨']
    ],
    granularities: [1, 2, 4],
    granularity: 1,
    bytes: 1024,
    hint: '100 笔独立付款指令组成一个批次，通过一次 HTTPS 请求提交。',
    unit: '笔付款指令'
  },
  clearing: {
    title: '清算数据交换',
    subtitle: '机构间清算条目与汇总信息',
    index: 'CLEARING / 02',
    badge: '批量明细',
    name: '机构间清算明细样本',
    mode: '发送机构提交清算条目 → 接收机构',
    payload: '机构标识、清算批号、汇总与明细',
    identity: '发送机构标识 → 接收端服务',
    from: '发送机构标识',
    to: '清算数据接收服务',
    originLabel: '发送机构',
    origin: '示例银行 A',
    channelLabel: '清算通道',
    channels: ['机构清算通道', '日终数据通道'],
    templates: [
      ['detail', '机构清算明细'],
      ['reconciliation', '对账条目'],
      ['netting', '净额汇总报文']
    ],
    granularities: [1, 4, 8],
    granularity: 1,
    bytes: 2048,
    hint: '1,000 条独立清算明细分为 10 块，每块 100 条，逐块等待确认。',
    unit: '条清算明细'
  },
  risk: {
    title: '风控接口调用',
    subtitle: '交易特征与查询请求',
    index: 'RISK API / 03',
    badge: '紧凑请求',
    name: '交易风险查询样本',
    mode: '交易应用提交特征 → 风控接口',
    payload: '查询编号、交易特征与设备摘要',
    identity: '调用应用标识 → 风控服务',
    from: '调用应用标识',
    to: '风控接口服务',
    originLabel: '调用应用',
    origin: '示例支付应用',
    channelLabel: '接口用途',
    channels: ['交易风险查询', '账户风险查询'],
    templates: [
      ['transaction', '交易特征请求'],
      ['account', '账户特征请求'],
      ['device', '设备特征请求']
    ],
    granularities: [1],
    granularity: 1,
    bytes: 512,
    hint: '2,000 个独立查询各发送一次 POST，固定 8 并发，连接空闲后立即发送下一条。',
    unit: '个特征查询'
  }
};
export const randomSeed = (): number => crypto.getRandomValues(new Uint32Array(1))[0]!;
export function defaultDraft(scene: Scene, seed = randomSeed()): BusinessDraft {
  const c = scenes[scene];
  return {
    name: c.name,
    template: c.templates[0]![0],
    origin: c.origin,
    channel: c.channels[0]!,
    granularity: c.granularity,
    bytes: c.bytes,
    seed
  };
}
export const rawBytes = (value: string): number => new TextEncoder().encode(value).byteLength;
export const encodeRaw = (value: string): string =>
  btoa(Array.from(new TextEncoder().encode(value), byte => String.fromCharCode(byte)).join(''));
export const decodeRaw = (value: string): string =>
  new TextDecoder('utf-8', { fatal: true }).decode(Uint8Array.from(atob(value), byte => byte.charCodeAt(0)));
function num(seed: number, index: number, salt: number): number {
  let x = (seed + Math.imul(index + 1, 7919) + salt) >>> 0;
  x ^= x << 13;
  x ^= x >>> 17;
  x ^= x << 5;
  return x >>> 0;
}
function buildRecord(scene: Scene, d: BusinessDraft, index: number): Record<string, unknown> {
  const r = (salt: number): number => num(d.seed, index, salt);
  const id = String(index + 1).padStart(3, '0');
  const prefix = { payment: 'PAY', clearing: 'CLR', risk: 'RSK' }[scene];
  const base = {
    schema: 'financial-workload-2',
    workload_profile_id: fixedWorkloads[scene].id,
    scene,
    message_id: `${prefix}-${d.seed}-${id}`,
    synthetic: true
  };
  if (scene === 'payment')
    return {
      ...base,
      template: d.template,
      debtor: d.origin,
      channel: d.channel,
      currency: 'CNY',
      instructions: Array.from({ length: d.granularity }, (_, j) => ({
        instruction_id: `P${d.seed}-${id}-${j + 1}`,
        creditor:
          d.template === 'salary'
            ? `示例员工${(r(j) % 50) + 1}`
            : d.template === 'transfer'
              ? `示例子公司${(r(j) % 12) + 1}`
              : `示例供应商${(r(j) % 30) + 1}`,
        amount_minor: 10000 + (r(j + 100) % 900000),
        purpose: d.template === 'salary' ? '薪资代发' : d.template === 'transfer' ? '内部调拨' : '采购付款'
      }))
    };
  if (scene === 'clearing') {
    const entries = Array.from({ length: d.granularity }, (_, j) => ({
      entry_id: `C${d.seed}-${id}-${j + 1}`,
      counterparty: `SIM-BANK-${(r(j) % 9) + 1}`,
      debit_minor: 10000 + (r(j + 20) % 500000),
      credit_minor: 10000 + (r(j + 40) % 500000)
    }));
    return {
      ...base,
      template: d.template,
      sender: d.origin,
      receiver: '示例银行 B',
      channel: d.channel,
      batch_ref: `BATCH-${String(d.seed).slice(-6)}`,
      currency: 'CNY',
      entry_count: entries.length,
      total_debit_minor: entries.reduce((s, e) => s + e.debit_minor, 0),
      total_credit_minor: entries.reduce((s, e) => s + e.credit_minor, 0),
      entries
    };
  }
  const features: Record<string, string | number> = {
    amount_minor: 10000 + (r(1) % 990000),
    currency: 'CNY',
    device_type: ['mobile', 'desktop', 'terminal'][r(2) % 3]!,
    hour_of_day: r(3) % 24,
    account_age_days: r(4) % 1800,
    transactions_24h: r(5) % 60
  };
  if (d.template === 'account') {
    delete features.device_type;
    features.account_type = ['corporate', 'retail'][r(6) % 2]!;
  }
  if (d.template === 'device') {
    delete features.account_age_days;
    features.device_age_days = r(7) % 365;
  }
  return {
    ...base,
    template: d.template,
    application: d.origin,
    endpoint: d.channel,
    query_id: `Q${d.seed}-${id}`,
    features
  };
}
export function generatePayloads(scene: Scene, draft: BusinessDraft): { raws: string[]; error: string | null } {
  const profile = fixedWorkloads[scene];
  draft = { ...draft, granularity: 1, bytes: profile.item_bytes };
  let error: string | null = null;
  const raws = Array.from({ length: profile.item_count }, (_, index) => {
    const record = buildRecord(scene, draft, index);
    let raw = JSON.stringify(record);
    if (draft.bytes) {
      record.test_extension = '';
      const minimum = rawBytes(JSON.stringify(record));
      if (minimum > draft.bytes)
        error = `当前内容至少需要 ${minimum} B，超出场景固定 ${draft.bytes} B；请缩短业务字段。`;
      else {
        record.test_extension = 'x'.repeat(draft.bytes - minimum);
        raw = JSON.stringify(record);
      }
    }
    if (rawBytes(raw) > 3072) error = '报文超过 3072 B 上限，请减少条目或缩短业务字段。';
    return raw;
  });
  return { raws, error };
}
export function applicationMetadata(scene: Scene, d: BusinessDraft): Record<string, unknown> {
  return {
    application: 'financial-workload',
    scenario_id: scene,
    encoding_version: 'financial-workload-json-2',
    workload_profile_id: fixedWorkloads[scene].id,
    profile_version: 'financial-fixed-1',
    seed: d.seed,
    message_count: fixedWorkloads[scene].item_count,
    entries_per_message: 1,
    target_payload_bytes: fixedWorkloads[scene].item_bytes
  };
}
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
export interface PayloadView {
  scene: Scene | 'legacy' | 'unknown';
  id: string;
  origin: string;
  count: string;
  value: string;
  granularity: number | null;
  template: string;
}
/** Read table values from the exact payload; unknown/legacy data is never regenerated. */
export function describeRaw(raw: string, index = 0): PayloadView {
  const unknown: PayloadView = {
    scene: 'unknown',
    id: `原文 ${index + 1}`,
    origin: '通用 / 未知编码',
    count: '—',
    value: '—',
    granularity: null,
    template: '原文数据'
  };
  try {
    const o: unknown = JSON.parse(raw);
    if (!object(o)) return unknown;
    const money = (n: number): string =>
      `${(n / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} CNY`;
    if (
      ['financial-workload-1', 'financial-workload-2'].includes(String(o.schema)) &&
      typeof o.message_id === 'string'
    ) {
      const common = { id: o.message_id, template: String(o.template ?? '') };
      if (
        o.scene === 'payment' &&
        typeof o.debtor === 'string' &&
        Array.isArray(o.instructions) &&
        o.instructions.every(v => object(v) && typeof v.amount_minor === 'number')
      )
        return {
          ...common,
          scene: 'payment',
          origin: o.debtor,
          count: `${o.instructions.length} 笔`,
          granularity: o.instructions.length,
          value: money(o.instructions.reduce((sum, v) => sum + v.amount_minor, 0))
        };
      if (
        o.scene === 'clearing' &&
        typeof o.sender === 'string' &&
        Array.isArray(o.entries) &&
        o.entries.every(v => object(v) && typeof v.debit_minor === 'number')
      )
        return {
          ...common,
          scene: 'clearing',
          origin: o.sender,
          count: `${o.entries.length} 条`,
          granularity: o.entries.length,
          value: money(o.entries.reduce((sum, v) => sum + v.debit_minor, 0))
        };
      if (o.scene === 'risk' && typeof o.application === 'string' && object(o.features))
        return {
          ...common,
          scene: 'risk',
          origin: o.application,
          count: scenes.risk.templates.find(t => t[0] === o.template)?.[1] ?? String(o.template),
          granularity: 1,
          value: `${Object.keys(o.features).length} 项`
        };
    }
    if (typeof o.instruction_id === 'string' && typeof o.debtor === 'string' && typeof o.amount_minor === 'number')
      return {
        scene: 'legacy',
        id: o.instruction_id,
        origin: o.debtor,
        count: '1 笔',
        value: money(o.amount_minor),
        granularity: 1,
        template: '旧版付款指令'
      };
    return unknown;
  } catch {
    return unknown;
  }
}
export function previewRaw(raw: string): string {
  try {
    const o: unknown = JSON.parse(raw);
    if (object(o) && typeof o.test_extension === 'string' && o.test_extension.length > 72)
      o.test_extension = `${o.test_extension.slice(0, 24)}… [共 ${o.test_extension.length} B，预览折叠]`;
    return JSON.stringify(o, null, 2);
  } catch {
    return raw;
  }
}
export const byteFormat = (n: number): string =>
  n >= 1048576
    ? `${(n / 1048576).toFixed(2)} MiB`
    : n >= 1024
      ? `${(n / 1024).toFixed(n % 1024 ? 1 : 0)} KiB`
      : `${n} B`;
export function sizeRange(raws: string[]): string {
  if (!raws.length) return '—';
  const sizes = raws.map(rawBytes),
    min = Math.min(...sizes),
    max = Math.max(...sizes);
  return min === max ? `${min.toLocaleString()} B` : `${min.toLocaleString()}–${max.toLocaleString()} B`;
}
export function downloadJson(name: string, value: unknown): void {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: 'application/json;charset=utf-8' })
  );
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
