/** Exact server digest framing; do not reserialize stored JSON before hashing. */
export async function datasetDigest(items: Uint8Array[], profileId?: string): Promise<string> {
  const encoder = new TextEncoder();
  const domain = encoder.encode(profileId ? `NGCC-DATASET-2\0financial-fixed-1\0${profileId}\0` : 'NGCC-DATASET-1\0');
  const bytes = new Uint8Array(domain.length + 4 + items.reduce((sum, raw) => sum + 4 + raw.length, 0));
  bytes.set(domain);
  const view = new DataView(bytes.buffer);
  view.setUint32(domain.length, items.length);
  let offset = domain.length + 4;
  for (const raw of items) {
    view.setUint32(offset, raw.length);
    bytes.set(raw, offset + 4);
    offset += 4 + raw.length;
  }
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte =>
    byte.toString(16).padStart(2, '0')
  ).join('');
}
