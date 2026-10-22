/** Shared editable bench-1 draft and bounded reads; legacy history lives separately. */
import { computed, ref, watch } from 'vue';
import { defineStore } from 'pinia';
import type { AlgorithmSelection } from './generated/contracts';
import * as api from './benchmark-api';
import { PqcControlError } from './control-api';

export const signatureKey = (value: AlgorithmSelection): string =>
  `${value.algorithm_id} / ${value.parameter_set_id} / ${value.implementation_id}`;
const message = (error: unknown): string => (error instanceof Error ? error.message : '请求失败');
const terminal = new Set(['completed', 'completed_with_failures', 'failed', 'cancelled', 'interrupted']);
export const usePqcExperimentStore = defineStore('pqc-benchmark', () => {
  const businessConfirmed = ref(false);
  const datasetSource = ref<'auto' | 'existing'>('auto');
  const datasetName = ref('');
  const selectedDatasetIds = ref<string[]>([]);
  const selectedSignatures = ref<AlgorithmSelection[]>([]);
  const selectedKeyEstablishmentIds = ref<string[]>([]);
  const selectedAuthenticationIds = ref(['auth-ecdsa-p256']);
  const selectedNetworkIds = ref(['local']);
  const repetitions = ref(5);
  const options = ref<api.Options | null>(null);
  const datasets = ref<api.Dataset[]>([]);
  const knownDatasets = ref<Record<string, api.Dataset>>({});
  const datasetPage = ref(1);
  const datasetTotal = ref(0);
  const datasetQuery = ref('');
  const optionsLoading = ref(false);
  const datasetsLoading = ref(false);
  const creating = ref(false);
  const starting = ref(false);
  const startPhase = ref('开始实验');
  const settingsError = ref<string | null>(null);
  const datasetError = ref<string | null>(null);
  const preview = ref<api.Preview | null>(null);
  const previewLoading = ref(false);
  const group = ref<api.Group | null>(null);
  const groupError = ref<string | null>(null);
  const history = ref<api.History[]>([]);
  const historyPage = ref(1);
  const historyTotal = ref(0);
  const historyLoading = ref(false);
  const samplePage = ref<api.Page<Record<string, unknown>> | null>(null);
  const baselineCaseId = ref<string | null>(null);
  const sampleCaseId = ref<string | null>(null);
  let active = true;
  let settingsActive = true;
  let initialized = false;
  let revision = 0;
  let previewScope: AbortController | null = null;
  let groupScope: AbortController | null = null;
  let previewTimer: ReturnType<typeof setTimeout> | null = null;
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pendingGroupRead: { key: string; promise: Promise<void> } | null = null;
  let groupRetryAt = 0;
  let groupRetryDelay = 0;
  let pending: { id: string; fingerprint: string; draft: api.Draft } | null = null;
  const draft = computed<api.Draft>(() => ({
    spec_version: 'bench-1',
    dataset: {
      source: datasetSource.value,
      dataset_id: datasetSource.value === 'existing' ? (selectedDatasetIds.value[0] ?? null) : null
    },
    message_signatures: selectedSignatures.value.map(item => ({ ...item })),
    key_establishment_ids: [...selectedKeyEstablishmentIds.value],
    tls_authentication_ids: [...selectedAuthenticationIds.value],
    network_profile_ids: [...selectedNetworkIds.value],
    repetitions: repetitions.value
  }));
  watch(
    [datasetSource, selectedDatasetIds, repetitions],
    () => {
      businessConfirmed.value = false;
    },
    { deep: true, flush: 'sync' }
  );
  const caseCount = computed(
    () =>
      selectedSignatures.value.length *
      selectedKeyEstablishmentIds.value.length *
      selectedAuthenticationIds.value.length *
      selectedNetworkIds.value.length
  );
  const submitReason = computed(() => {
    if (!options.value) return '实验能力尚未加载';
    if (!Number.isInteger(repetitions.value) || repetitions.value < 1 || repetitions.value > 100)
      return '重复次数须为1至100的整数';
    if (!caseCount.value) return '请选择消息签名、密钥建立、认证和网络';
    if (
      caseCount.value > options.value.limits.cases ||
      caseCount.value * repetitions.value > options.value.limits.repeats
    )
      return '组合或总轮数超过当前环境上限';
    if (
      datasetSource.value === 'existing' &&
      (selectedDatasetIds.value.length !== 1 ||
        !knownDatasets.value[selectedDatasetIds.value[0]!] ||
        knownDatasets.value[selectedDatasetIds.value[0]!]?.deleted_at)
    )
      return '请选择一份可访问的100条数据';
    if (
      selectedSignatures.value.some(
        sig =>
          !options.value?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability
            .available
      )
    )
      return '已选签名已失效，请修正选择';
    for (const [ids, choices] of [
      [selectedKeyEstablishmentIds.value, options.value.key_establishments],
      [selectedAuthenticationIds.value, options.value.tls_authentications],
      [selectedNetworkIds.value, options.value.network_profiles]
    ] as [string[], api.Choice[]][]) {
      if (ids.some(id => !choices.find(item => item.id === id)?.available)) return '已选配置暂不可用，请修正选择';
    }
    return null;
  });
  async function makePreview(): Promise<void> {
    if (submitReason.value || !active || !settingsActive) return;
    previewScope?.abort();
    const scope = new AbortController();
    previewScope = scope;
    const current = ++revision;
    const snapshot = JSON.stringify(draft.value);
    previewLoading.value = true;
    settingsError.value = null;
    try {
      const value = await api.preview(draft.value, { signal: scope.signal });
      if (!scope.signal.aborted && revision === current && snapshot === JSON.stringify(draft.value))
        preview.value = value;
    } catch (error) {
      if (!scope.signal.aborted && current === revision) settingsError.value = message(error);
    } finally {
      if (previewScope === scope) previewLoading.value = false;
    }
  }
  watch(
    draft,
    () => {
      revision += 1;
      previewScope?.abort();
      preview.value = null;
      previewLoading.value = false;
      if (!starting.value) pending = null;
      if (previewTimer) clearTimeout(previewTimer);
      if (active && settingsActive && !starting.value) previewTimer = setTimeout(() => void makePreview(), 300);
      try {
        localStorage.setItem('ngcc-benchmark-bench-1-draft', JSON.stringify(draft.value));
      } catch {
        /* optional persistence */
      }
    },
    { deep: true }
  );
  async function loadDatasets(page = datasetPage.value): Promise<void> {
    datasetsLoading.value = true;
    datasetError.value = null;
    try {
      const value = await api.datasets(page, datasetQuery.value);
      datasets.value = value.items;
      datasetPage.value = page;
      datasetTotal.value = value.total;
      for (const item of value.items) knownDatasets.value[item.dataset_id] = item;
    } catch (error) {
      datasetError.value = message(error);
    } finally {
      datasetsLoading.value = false;
    }
  }
  function selectDataset(id: string | null): void {
    datasetSource.value = id ? 'existing' : 'auto';
    selectedDatasetIds.value = id ? [id] : [];
  }
  async function createBatches(_counts: number[], name: string): Promise<boolean> {
    if (creating.value) return false;
    creating.value = true;
    datasetError.value = null;
    try {
      const value = await api.createDataset(name);
      knownDatasets.value[value.dataset_id] = value;
      selectDataset(value.dataset_id);
      await loadDatasets(1);
      return true;
    } catch (error) {
      datasetError.value = message(error);
      return false;
    } finally {
      creating.value = false;
    }
  }
  async function removeDataset(id: string): Promise<void> {
    try {
      const value = await api.removeDataset(id);
      if (knownDatasets.value[id]) knownDatasets.value[id].deleted_at = value.deleted_at;
      await loadDatasets();
    } catch (error) {
      datasetError.value = message(error);
    }
  }
  async function initializeSettings(): Promise<void> {
    activateReadOnly();
    settingsActive = true;
    optionsLoading.value = true;
    try {
      options.value = await api.options();
      if (!initialized) {
        initialized = true;
        let restored = false;
        try {
          const saved = JSON.parse(localStorage.getItem('ngcc-benchmark-bench-1-draft') ?? 'null') as api.Draft | null;
          if (
            saved?.spec_version === 'bench-1' &&
            Array.isArray(saved.message_signatures) &&
            Array.isArray(saved.key_establishment_ids) &&
            Array.isArray(saved.tls_authentication_ids) &&
            Array.isArray(saved.network_profile_ids)
          ) {
            restored = true;
            datasetSource.value = saved.dataset.source;
            selectedDatasetIds.value = saved.dataset.dataset_id ? [saved.dataset.dataset_id] : [];
            selectedSignatures.value = saved.message_signatures;
            selectedKeyEstablishmentIds.value = saved.key_establishment_ids;
            selectedAuthenticationIds.value = saved.tls_authentication_ids;
            selectedNetworkIds.value = saved.network_profile_ids;
            repetitions.value = saved.repetitions;
          }
        } catch {
          /* obsolete draft */
        }
        if (!restored && !selectedSignatures.value.length) {
          const sig =
            options.value.signatures.find(
              item =>
                item.capability.available &&
                item.selection.algorithm_id === 'ml-dsa' &&
                item.selection.parameter_set_id === '65'
            ) ?? options.value.signatures.find(item => item.capability.available);
          if (sig) selectedSignatures.value = [sig.selection];
        }
        if (!restored && !selectedKeyEstablishmentIds.value.length)
          selectedKeyEstablishmentIds.value = ['ke-x25519-mlkem768'];
      }
      await loadDatasets();
      for (const id of selectedDatasetIds.value) {
        try {
          knownDatasets.value[id] = (await api.dataset(id)).metadata;
        } catch {
          delete knownDatasets.value[id];
        }
      }
      await makePreview();
    } catch (error) {
      settingsError.value = message(error);
    } finally {
      optionsLoading.value = false;
    }
  }
  function reuseGroup(): void {
    if (!group.value || starting.value) return;
    activateReadOnly();
    const config = group.value.config;
    selectedSignatures.value = config.draft.message_signatures.map(item => ({ ...item }));
    selectedKeyEstablishmentIds.value = [...config.draft.key_establishment_ids];
    selectedAuthenticationIds.value = [...config.draft.tls_authentication_ids];
    selectedNetworkIds.value = [...config.draft.network_profile_ids];
    repetitions.value = config.draft.repetitions;
    knownDatasets.value[config.dataset.dataset_id] = { ...config.dataset };
    selectDataset(config.dataset.dataset_id);
    businessConfirmed.value = false;
    // Do not restore an older persisted draft over this explicitly chosen group.
    initialized = true;
  }
  async function start(): Promise<string | null> {
    if (starting.value || submitReason.value) return null;
    starting.value = true;
    startPhase.value = '提交中';
    settingsError.value = null;
    const fingerprint = JSON.stringify(draft.value);
    if (!pending || pending.fingerprint !== fingerprint)
      pending = { id: crypto.randomUUID(), fingerprint, draft: JSON.parse(fingerprint) as api.Draft };
    try {
      const value = await api.create(pending.id, pending.draft);
      pending = null;
      await loadDatasets(1);
      return value.group_id;
    } catch (error) {
      settingsError.value = message(error);
      if (error instanceof PqcControlError) pending = null;
      return null;
    } finally {
      starting.value = false;
      startPhase.value = '开始实验';
    }
  }
  async function loadHistory(page = historyPage.value): Promise<void> {
    historyLoading.value = true;
    groupError.value = null;
    try {
      const value = await api.history(page);
      history.value = value.items;
      historyPage.value = page;
      historyTotal.value = value.total;
    } catch (error) {
      groupError.value = message(error);
    } finally {
      historyLoading.value = false;
    }
  }
  function openGroup(id: string, page = 1): Promise<void> {
    if (group.value && group.value.group_id !== id) {
      group.value = null;
      baselineCaseId.value = null;
      sampleCaseId.value = null;
    }
    const key = JSON.stringify([id, page, baselineCaseId.value, sampleCaseId.value]);
    if (pendingGroupRead?.key === key && !groupScope?.signal.aborted) return pendingGroupRead.promise;
    const promise = readGroup(id, page).finally(() => {
      if (pendingGroupRead?.promise === promise) pendingGroupRead = null;
    });
    pendingGroupRead = { key, promise };
    return promise;
  }
  async function readGroup(id: string, page: number): Promise<void> {
    if (!active) return;
    groupScope?.abort();
    if (pollTimer) clearTimeout(pollTimer);
    if (groupRetryAt > Date.now()) {
      pollTimer = setTimeout(() => void openGroup(id, page), groupRetryAt - Date.now());
      return;
    }
    const scope = new AbortController();
    groupScope = scope;
    groupError.value = null;
    try {
      const [value, samples] = await Promise.all([
        api.group(id, { signal: scope.signal }, baselineCaseId.value),
        api.samples(id, page, { signal: scope.signal }, sampleCaseId.value)
      ]);
      if (scope.signal.aborted || !active) return;
      group.value = value;
      samplePage.value = samples;
      groupRetryAt = 0;
      groupRetryDelay = 0;
      if (!terminal.has(value.status)) pollTimer = setTimeout(() => void openGroup(id, page), 1000);
    } catch (error) {
      if (scope.signal.aborted || !active) return;
      scope.abort();
      if (error instanceof PqcControlError && (error.code === '2500' || error.http_status === 429)) {
        groupRetryDelay = Math.min(groupRetryDelay ? groupRetryDelay * 2 : 60000, 300000);
        groupRetryAt = Date.now() + groupRetryDelay;
        groupError.value = `${message(error)}。已暂停刷新，${groupRetryDelay / 1000} 秒后自动重试。`;
        pollTimer = setTimeout(() => void openGroup(id, page), groupRetryDelay);
      } else groupError.value = message(error);
    }
  }
  async function cancelGroup(): Promise<void> {
    if (group.value) {
      try {
        await api.cancel(group.value.group_id);
        await openGroup(group.value.group_id);
      } catch (error) {
        groupError.value = message(error);
      }
    }
  }
  function release(): void {
    active = false;
    revision += 1;
    previewScope?.abort();
    groupScope?.abort();
    if (previewTimer) clearTimeout(previewTimer);
    if (pollTimer) clearTimeout(pollTimer);
  }
  function activateReadOnly(): void {
    active = true;
    settingsActive = false;
    revision += 1;
    previewScope?.abort();
    groupScope?.abort();
    if (previewTimer) clearTimeout(previewTimer);
    if (pollTimer) clearTimeout(pollTimer);
  }
  return {
    businessConfirmed,
    datasetSource,
    datasetName,
    selectedDatasetIds,
    selectedSignatures,
    selectedKeyEstablishmentIds,
    selectedAuthenticationIds,
    selectedNetworkIds,
    repetitions,
    options,
    datasets,
    knownDatasets,
    datasetPage,
    datasetTotal,
    datasetQuery,
    optionsLoading,
    datasetsLoading,
    creating,
    starting,
    startPhase,
    settingsError,
    datasetError,
    preview,
    previewLoading,
    group,
    groupError,
    history,
    historyPage,
    historyTotal,
    historyLoading,
    samplePage,
    baselineCaseId,
    sampleCaseId,
    draft,
    caseCount,
    submitReason,
    makePreview,
    loadDatasets,
    selectDataset,
    createBatches,
    removeDataset,
    initializeSettings,
    reuseGroup,
    start,
    loadHistory,
    openGroup,
    cancelGroup,
    release,
    activateReadOnly
  };
});
