// Only the test harness uses this transport; application code calls the real Dataset API.
import { control as existingControl } from '../benchmark/ui-review/control.js';
import { datasetDigest } from '@/features/financial-business/digest';
export { PqcControlError } from '../benchmark/ui-review/control.js';
const saved = new Map();
const uploads = new Map();
window.__financialCalls = [];
export async function control(config) {
  window.__financialCalls.push(structuredClone(config));
  const method = (config.method || 'get').toLowerCase();
  if (window.__realAcceptance && config.url.includes('/bench/experiments')) {
    const bundle = window.__realAcceptance, group = bundle.group;
    if (config.url.endsWith('/samples')) return { items: bundle.samples, page: 1, page_size: 20, total: bundle.samples.length };
    if (config.url.endsWith('/experiments')) return { items: [{ group_id: group.group_id, created_at: group.config.created_at, status: group.status, case_count: 1, planned_repeats: 1 }], page: 1, page_size: 20, total: 1 };
    return group;
  }
  if (config.url.includes('/dataset-uploads')) {
    if (window.__financialApiFailure) throw new Error('Dataset API 暂不可用');
    const parts = config.url.split('/dataset-uploads')[1].split('/').filter(Boolean);
    if (!parts.length) { uploads.set(config.data.client_request_id, { ...config.data, items: [] }); return {}; }
    const upload = uploads.get(parts[0]);
    if (parts[1] === 'chunks') { upload.items.push(...config.data.items); return {}; }
    const items = upload.items, raws = items.map(item => Uint8Array.from(atob(item), c => c.charCodeAt(0)));
    const dataset_id = crypto.randomUUID();
    const checksum = await datasetDigest(raws, upload.workload_profile_id);
    if (checksum !== config.data.dataset_digest) throw new Error('Upload digest mismatch');
    const metadata = { dataset_id, display_name: upload.name, item_count: items.length, workload_profile_id: upload.workload_profile_id, profile_version: 'financial-fixed-1', raw_bytes: raws.reduce((sum, raw) => sum + raw.length, 0), generator_version: 'encoded-1', seed: null, dataset_digest: checksum, created_at: new Date().toISOString(), deleted_at: null };
    saved.set(dataset_id, { metadata, items, sizes: raws.map(raw => raw.length) });
    return metadata;
  }
  if (!config.url.includes('/datasets')) return existingControl(config);
  if (window.__financialApiFailure) throw new Error('Dataset API 暂不可用');
  const id = config.url.split('/datasets/')[1];
  if (method === 'post') {
    const items = config.data.items;
    if (!items || items.length !== 100) throw new Error('Expected 100 encoded messages');
    const dataset_id = crypto.randomUUID();
    const raws = items.map(item => Uint8Array.from(atob(item), c => c.charCodeAt(0)));
    if (raws.some(raw => raw.length > 3072)) throw new Error('Payload exceeds 3072 bytes');
    const metadata = { dataset_id, display_name: config.data.name, item_count:100, raw_bytes:raws.reduce((sum, r) => sum+r.length,0), generator_version:'encoded-1', seed:null, dataset_digest:await datasetDigest(raws), created_at:new Date().toISOString(), deleted_at:null };
    saved.set(dataset_id, { metadata, items, sizes: raws.map(raw => raw.length) });
    return metadata;
  }
  if (method === 'delete') { const d = saved.get(id); d.metadata.deleted_at = new Date().toISOString(); return { deleted_at:d.metadata.deleted_at }; }
  const page = Number(config.params?.page || 1);
  if (id) {
    const d = saved.get(id); if (!d) throw new Error('Dataset not found');
    return { metadata:d.metadata, page, page_size:20, total:d.items.length, items:d.items.slice((page-1)*20,page*20).map((payload_b64, i) => ({ item_index:(page-1)*20+i+1, payload_b64, raw_bytes:d.sizes[(page-1)*20+i] })) };
  }
  const items = [...saved.values()].map(d => d.metadata).filter(d => !d.deleted_at && d.display_name.includes(config.params?.q || ''));
  return { page, page_size:20, total:items.length, items:items.slice((page-1)*20,page*20) };
}
