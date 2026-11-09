import { computed, onScopeDispose, reactive, ref } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import * as api from '@/service/pqc/benchmark-api';
import type { BusinessDraft, Scene } from './payload';
import {
  applicationMetadata,
  defaultDraft,
  decodeRaw,
  encodeRaw,
  generatePayloads,
  fixedWorkloads,
  workloadById,
  rawBytes
} from './payload';
import { datasetDigest } from './digest';

export function useBusinessDraft() {
  const store = usePqcExperimentStore();
  const scene = ref<Scene>('payment');
  const drafts = reactive<Record<Scene, BusinessDraft>>({
    payment: defaultDraft('payment'),
    clearing: defaultDraft('clearing'),
    risk: defaultDraft('risk')
  });
  const draft = computed(() => drafts[scene.value]);
  const generated = computed(() => generatePayloads(scene.value, draft.value));
  const saved = ref<{ dataset: api.Dataset; raws: string[]; items: string[]; sizes: number[] } | null>(null);
  const busy = ref(false),
    error = ref<string | null>(null);
  let active = true;
  onScopeDispose(() => {
    active = false;
  });
  const raws = computed(() => saved.value?.raws ?? generated.value.raws);
  const sizes = computed(() => saved.value?.sizes ?? raws.value.map(rawBytes));
  const payloadError = computed(() =>
    saved.value
      ? null
      : !draft.value.name.trim()
        ? '请填写业务样本名称。'
        : !draft.value.origin.trim()
          ? '请填写发起主体。'
          : generated.value.error
  );
  const unresolved = computed(
    () => store.datasetSource === 'existing' && store.selectedDatasetIds[0] !== saved.value?.dataset.dataset_id
  );
  const invalid = computed(
    () =>
      (unresolved.value ? '所选样本尚未完整读取，请重试或新建草稿。' : null) ||
      payloadError.value ||
      (!Number.isInteger(store.repetitions) || store.repetitions < 1 || store.repetitions > 100
        ? '连接轮次需为 1–100 之间的整数。'
        : !store.selectedNetworkIds.length ||
            store.selectedNetworkIds.some(id => !['local', 'delay20', 'limited'].includes(id))
          ? '请选择至少一个有效网络场景。'
          : saved.value?.dataset.deleted_at
            ? '所选数据集已删除，请选择其他样本。'
            : saved.value && !saved.value.dataset.workload_profile_id
              ? '历史格式，仅供查看/旧实验；新固定场景请生成新样本。'
              : null)
  );
  function switchScene(value: Scene): void {
    if (busy.value || (value === scene.value && !saved.value)) return;
    scene.value = value;
    saved.value = null;
    error.value = null;
    store.selectDataset(null);
  }
  function edit(): void {
    // Historical data is immutable; new drafts use this scene's retained generation settings.
    saved.value = null;
    store.selectDataset(null);
    error.value = null;
  }
  async function save(): Promise<boolean> {
    if (busy.value || store.starting || invalid.value) return false;
    if (saved.value) {
      store.selectDataset(saved.value.dataset.dataset_id);
      return true;
    }
    busy.value = true;
    error.value = null;
    const snapshot = [...raws.value],
      d = { ...draft.value },
      s = scene.value;
    try {
      const items = snapshot.map(encodeRaw);
      const checksum = await datasetDigest(
        snapshot.map(raw => new TextEncoder().encode(raw)),
        fixedWorkloads[s].id
      );
      const value = await api.createFixedDataset(
        d.name.trim(),
        items,
        fixedWorkloads[s].id,
        checksum,
        applicationMetadata(s, d)
      );
      if (!active) return false;
      store.knownDatasets[value.dataset_id] = value;
      saved.value = { dataset: value, raws: snapshot, items, sizes: snapshot.map(rawBytes) };
      store.selectDataset(value.dataset_id);
      return true;
    } catch (cause) {
      if (active) error.value = cause instanceof Error ? cause.message : '保存失败，请重试';
      return false;
    } finally {
      busy.value = false;
    }
  }
  async function useDataset(id: string): Promise<boolean> {
    if (busy.value || store.starting) return false;
    busy.value = true;
    error.value = null;
    try {
      const rows: { item_index: number; raw_bytes: number; payload_b64: string }[] = [];
      let metadata: api.Dataset | null = null;
      for (let page = 1; ; page++) {
        const value = await api.dataset(id, page);
        if (!active) return false;
        metadata = value.metadata;
        const profile = workloadById(metadata.workload_profile_id);
        if (
          metadata.deleted_at ||
          value.total !== metadata.item_count ||
          (profile ? metadata.item_count !== profile.item_count : metadata.item_count !== 100)
        )
          throw new Error('数据集规模或场景版本不匹配。');
        rows.push(...value.items);
        if (rows.length >= value.total) break;
        if (!value.items.length || page >= 100) throw new Error('数据集分页读取不完整，请重试。');
      }
      rows.sort((a, b) => a.item_index - b.item_index);
      if (!metadata || rows.length !== metadata.item_count || rows.some((row, index) => row.item_index !== index + 1))
        throw new Error('数据集报文不完整，请重试。');
      const bytes = rows.map(row => Uint8Array.from(atob(row.payload_b64), char => char.charCodeAt(0)));
      if (
        bytes.some((raw, index) => raw.length !== rows[index]!.raw_bytes) ||
        (await datasetDigest(bytes, metadata.workload_profile_id)) !== metadata.dataset_digest
      )
        throw new Error('数据集摘要校验失败，请重新读取。');
      const decoded = rows.map(row => {
        try {
          return decodeRaw(row.payload_b64);
        } catch {
          return `[非 UTF-8 原文 · Base64]\n${row.payload_b64}`;
        }
      });
      const matched = (Object.keys(fixedWorkloads) as Scene[]).find(
        key => fixedWorkloads[key].id === metadata!.workload_profile_id
      );
      if (matched) scene.value = matched;
      saved.value = {
        dataset: metadata,
        raws: decoded,
        items: rows.map(r => r.payload_b64),
        sizes: rows.map(r => r.raw_bytes)
      };
      store.knownDatasets[id] = metadata;
      store.selectDataset(id);
      return true;
    } catch (cause) {
      if (active) error.value = cause instanceof Error ? cause.message : '样本读取失败';
      return false;
    } finally {
      busy.value = false;
    }
  }
  return {
    scene,
    draft,
    saved,
    busy,
    error,
    raws,
    sizes,
    payloadError,
    invalid,
    unresolved,
    switchScene,
    edit,
    save,
    useDataset
  };
}
