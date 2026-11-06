// Only the test harness uses this transport; application code calls the real Dataset API.
import { control as existingControl } from '../benchmark/ui-review/control.js';
export { PqcControlError } from '../benchmark/ui-review/control.js';
const saved = new Map();
window.__financialCalls = [];
export async function control(config) {
  window.__financialCalls.push(structuredClone(config));
  const method = (config.method || 'get').toLowerCase();
  if (!config.url.includes('/datasets')) return existingControl(config);
  if (window.__financialApiFailure) throw new Error('Dataset API 暂不可用');
  const id = config.url.split('/datasets/')[1];
  if (method === 'post') {
    const items = config.data.items;
    if (!items || items.length !== 100) throw new Error('Expected 100 encoded messages');
    const dataset_id = crypto.randomUUID();
    const raws = items.map(item => Uint8Array.from(atob(item), c => c.charCodeAt(0)));
    if (raws.some(raw => raw.length > 3072)) throw new Error('Payload exceeds 3072 bytes');
    const metadata = { dataset_id, display_name: config.data.name, item_count:100, raw_bytes:raws.reduce((sum, r) => sum+r.length,0), generator_version:'encoded-1', seed:null, dataset_digest:'fixture-server-digest', created_at:new Date().toISOString(), deleted_at:null };
    saved.set(dataset_id, { metadata, items, sizes: raws.map(raw => raw.length) });
    return metadata;
  }
  if (method === 'delete') { const d = saved.get(id); d.metadata.deleted_at = new Date().toISOString(); return { deleted_at:d.metadata.deleted_at }; }
  const page = Number(config.params?.page || 1);
  if (id) {
    const d = saved.get(id); if (!d) throw new Error('Dataset not found');
    return { metadata:d.metadata, page, page_size:20, total:100, items:d.items.slice((page-1)*20,page*20).map((payload_b64, i) => ({ item_index:(page-1)*20+i+1, payload_b64, raw_bytes:d.sizes[(page-1)*20+i] })) };
  }
  const items = [...saved.values()].map(d => d.metadata).filter(d => !d.deleted_at && d.display_name.includes(config.params?.q || ''));
  return { page, page_size:20, total:items.length, items:items.slice((page-1)*20,page*20) };
}
