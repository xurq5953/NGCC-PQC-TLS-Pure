/** Synthetic instruction encoding only; all execution uses bench-1. */
export function encodePaymentDataset(seed: number): { items: string[]; metadata: Record<string, unknown> } {
  const records = Array.from({ length: 100 }, (_, index) => ({
    instruction_id: `SIM-${seed}-${String(index + 1).padStart(3, '0')}`,
    debtor: `SYNTHETIC-${(index % 10) + 1}`,
    creditor: `SYNTHETIC-${((index + 3) % 10) + 1}`,
    amount_minor: 100 + ((seed + index * 7919) % 100000),
    currency: 'CNY', memo: '模拟指令确认'
  }));
  const items = records.map(record => {
    const raw = new TextEncoder().encode(JSON.stringify(record));
    return btoa(Array.from(raw, value => String.fromCharCode(value)).join(''));
  });
  return { items, metadata: { application: 'payment', encoding_version: 'synthetic-payment-json-1', seed, items: records.map((record, index) => ({ item_index: index + 1, ...record })) } };
}

export function describePaymentPayload(value: string): string {
  try {
    const raw = Uint8Array.from(atob(value), item => item.charCodeAt(0));
    const record = JSON.parse(new TextDecoder().decode(raw)) as { instruction_id: string; debtor: string; creditor: string; amount_minor: number; currency: string };
    return `${record.instruction_id} · ${record.debtor} → ${record.creditor} · ${(record.amount_minor / 100).toFixed(2)} ${record.currency}（模拟）`;
  } catch { return '无法按模拟付款格式展示'; }
}
