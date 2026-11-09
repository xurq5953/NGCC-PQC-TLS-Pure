import { describe, expect, it } from 'vitest';
import {
  applicationMetadata,
  defaultDraft,
  decodeRaw,
  describeRaw,
  encodeRaw,
  generatePayloads,
  fixedWorkloads,
  previewRaw,
  rawBytes,
  scenes
} from '../payload';
import type { Scene } from '../payload';

describe('financial application payloads', () => {
  it.each<Scene>(['payment', 'clearing', 'risk'])(
    '%s generates the fixed number of deterministic complete messages at the exact UTF-8 target',
    scene => {
      const d = defaultDraft(scene, 4294967295);
      const result = generatePayloads(scene, d);
      expect(result.error).toBeNull();
      expect(result.raws).toHaveLength(fixedWorkloads[scene].item_count);
      expect(new Set(result.raws).size).toBe(fixedWorkloads[scene].item_count);
      expect(result.raws).toEqual(generatePayloads(scene, d).raws);
      for (const raw of result.raws) {
        expect(rawBytes(raw)).toBe(d.bytes);
        expect(decodeRaw(encodeRaw(raw))).toBe(raw);
        expect(describeRaw(raw).scene).toBe(scene);
      }
      expect(applicationMetadata(scene, d)).toMatchObject({
        scenario_id: scene,
        seed: d.seed,
        message_count: fixedWorkloads[scene].item_count
      });
    }
  );
  it.each<Scene>(['payment', 'clearing', 'risk'])(
    '%s keeps fixed size and single-item granularity when draft fields are changed',
    scene => {
      for (const [template] of scenes[scene].templates)
        for (const granularity of scenes[scene].granularities) {
          const d = { ...defaultDraft(scene, 23), template, granularity, bytes: 0 };
          const { raws, error } = generatePayloads(scene, d);
          expect(error).toBeNull();
          expect(
            raws.every(raw => rawBytes(raw) === fixedWorkloads[scene].item_bytes && raw.includes('test_extension'))
          ).toBe(true);
          expect(describeRaw(raws[0]!).granularity).toBe(1);
          const o = JSON.parse(raws[0]!);
          if (scene === 'clearing') {
            expect(o.total_debit_minor).toBe(
              o.entries.reduce((sum: number, e: { debit_minor: number }) => sum + e.debit_minor, 0)
            );
            expect(o.total_credit_minor).toBe(
              o.entries.reduce((sum: number, e: { credit_minor: number }) => sum + e.credit_minor, 0)
            );
          }
          if (scene === 'risk') {
            expect(o.features).not.toHaveProperty('risk_score');
            expect(o).not.toHaveProperty('decision');
          }
        }
    }
  );
  it('rejects undersized targets without truncating any fields and counts multibyte names', () => {
    const d = { ...defaultDraft('clearing', 55), origin: '合成机构甲'.repeat(200), granularity: 8, bytes: 512 };
    const result = generatePayloads('clearing', d);
    expect(result.error).toBeTruthy();
    expect(JSON.parse(result.raws[0]!).entries).toHaveLength(1);
    expect(JSON.parse(result.raws[0]!).sender).toBe(d.origin);
    expect(rawBytes(result.raws[0]!)).toBeGreaterThan(result.raws[0]!.length);
    d.origin = '合成机构甲';
    expect(generatePayloads('clearing', d).raws.every(raw => rawBytes(raw) === 2048)).toBe(true);
  });
  it('adapts legacy payment and keeps unknown raw content available', () => {
    expect(describeRaw('{"instruction_id":"old","debtor":"合成主体","amount_minor":135}')).toMatchObject({
      scene: 'legacy',
      value: '1.35 CNY'
    });
    expect(describeRaw('generic message')).toMatchObject({ scene: 'unknown' });
    expect(
      describeRaw('{"schema":"financial-workload-1","scene":"payment","message_id":"bad","instructions":[null]}').scene
    ).toBe('unknown');
    expect(previewRaw('generic message')).toBe('generic message');
  });
  it('folds only the display while preserving the complete source', () => {
    const raw = generatePayloads('payment', defaultDraft('payment', 1)).raws[0]!;
    expect(previewRaw(raw)).toContain('预览折叠');
    expect(rawBytes(raw)).toBe(1024);
    expect(JSON.parse(raw).test_extension).not.toContain('预览折叠');
  });
});
