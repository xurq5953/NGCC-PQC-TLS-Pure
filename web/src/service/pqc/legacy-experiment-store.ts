/** Editable settings and submitted Group reads have independent request scopes. */
import { computed, ref, watch } from 'vue';
import { defineStore } from 'pinia';
import type {
  AlgorithmSelection,
  DatasetSummary,
  ExperimentCreateRequest,
  ExperimentGroupSummary,
  ExperimentOptions,
  ExperimentPreview,
  ExperimentResultPage,
  ExperimentSelection
} from './generated/contracts';
import * as api from './api';

export function signatureKey(value: AlgorithmSelection): string {
  return `${value.algorithm_id} / ${value.parameter_set_id} / ${value.implementation_id}`;
}

const TERMINAL = new Set([
  'COMPLETED',
  'COMPLETED_WITH_REJECTIONS',
  'FAILED',
  'PARTIAL_FAILED',
  'CANCELLED',
  'PARTIAL_CANCELLED'
]);
const message = (value: unknown): string => (value instanceof Error ? value.message : '请求失败');

export const usePqcExperimentStore = defineStore('pqc-experiments', () => {
  const datasetSource = ref<'auto' | 'existing'>('auto');
  const datasetName = ref('');
  const starting = ref(false);
  const startPhase = ref('开始实验');
  const selectedDatasetIds = ref<string[]>([]);
  const previewDatasetId = ref<string | null>(null);
  const selectedSignatures = ref<AlgorithmSelection[]>([]);
  const selectedKeyEstablishmentIds = ref<string[]>([]);
  const selectedScenarios = ref<ExperimentSelection['scenarios']>(['normal']);
  const selectedExperimentId = ref<string | null>(null);
  const selectedChildRunId = ref<string | null>(null);
  const options = ref<ExperimentOptions | null>(null);
  const datasets = ref<DatasetSummary[]>([]);
  const knownDatasets = ref<Record<string, DatasetSummary>>({});
  const datasetPage = ref(1);
  const datasetTotal = ref(0);
  const history = ref<ExperimentGroupSummary[]>([]);
  const historyPage = ref(1);
  const historyTotal = ref(0);
  const preview = ref<ExperimentPreview | null>(null);
  const group = ref<ExperimentGroupSummary | null>(null);
  const results = ref<ExperimentResultPage | null>(null);
  const resultPage = ref(1);
  const optionsLoading = ref(false);
  const datasetsLoading = ref(false);
  const previewLoading = ref(false);
  const submitting = ref(false);
  const creating = ref(false);
  const groupLoading = ref(false);
  const cancelLoading = ref(false);
  const settingsError = ref<string | null>(null);
  const datasetError = ref<string | null>(null);
  const groupError = ref<string | null>(null);
  let previewController: AbortController | null = null;
  let datasetsController: AbortController | null = null;
  let optionsController: AbortController | null = null;
  let groupController: AbortController | null = null;
  let historyController: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let generation = 0;
  let groupFlight: Promise<void> | null = null;
  let groupFlightKey = '';
  const membershipScopes = new Set<AbortController>();
  let submission: ExperimentCreateRequest | null = null;
  let batchRequest: { fingerprint: string; client_request_id: string } | null = null;
  let previewRevision = 0;
  let previewTimer: ReturnType<typeof setTimeout> | null = null;
  let defaultsApplied = false;
  let suspended = false;
  let preparedAutoDatasetId: string | null = null;

  const selection = computed<ExperimentSelection>(() => ({
    control_contract_version: '1.1.0',
    dataset_ids: [...selectedDatasetIds.value],
    signatures: selectedSignatures.value.map(value => ({ ...value })),
    key_establishment_ids: [...selectedKeyEstablishmentIds.value],
    scenarios: ['normal']
  }));
  const invalidSelection = computed(() => {
    if (!options.value) return '实验能力尚未加载';
    if (
      (datasetSource.value === 'existing' && selectedDatasetIds.value.length !== 1) ||
      !selectedSignatures.value.length ||
      !selectedKeyEstablishmentIds.value.length ||
      !selectedScenarios.value.length
    )
      return '请选择一份数据、消息签名和 TLS 密钥建立';
    if (
      datasetSource.value === 'existing' &&
      selectedDatasetIds.value.some(id => !knownDatasets.value[id] || knownDatasets.value[id].deleted_at)
    )
      return '已选批次已删除或不可访问，请修正选择';
    if (
      datasetSource.value === 'existing' &&
      selectedDatasetIds.value.some(id => knownDatasets.value[id]?.item_count !== 100)
    )
      return '本版固定使用100条数据；其他规模仅可查看历史';
    if (
      selectedSignatures.value.some(
        sig =>
          !options.value?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability
            .available
      )
    )
      return '已选签名已失效，请修正选择';
    if (
      selectedKeyEstablishmentIds.value.some(
        id => !options.value?.key_establishments.find(item => item.key_establishment_id === id)?.available
      )
    )
      return '已选密钥建立配置已失效，请修正选择';
    if (!options.value.scenarios.find(item => item.id === 'normal')?.available) return '完整链路暂不可用';
    if (selectedSignatures.value.length * selectedKeyEstablishmentIds.value.length > options.value.limits.cases)
      return '组合数超过当前环境上限';
    return null;
  });
  const submitReason = computed(() => invalidSelection.value);

  watch(
    [selection, datasetSource, selectedScenarios],
    () => {
      previewController?.abort();
      previewRevision += 1;
      preview.value = null;
      previewLoading.value = false;
      submission = null;
      if (previewTimer) clearTimeout(previewTimer);
      if (!suspended && !starting.value && datasetSource.value === 'existing')
        previewTimer = setTimeout(() => void makePreview(), 300);
    },
    { deep: true, flush: 'sync' }
  );

  async function loadOptions(): Promise<void> {
    suspended = false;
    settingsError.value = null;
    optionsController?.abort();
    const scope = new AbortController();
    optionsController = scope;
    optionsLoading.value = true;
    try {
      const value = await api.fetchExperimentOptions({ signal: scope.signal });
      if (scope.signal.aborted) return;
      if (options.value?.catalog_revision !== value.catalog_revision) {
        previewController?.abort();
        preview.value = null;
      }
      options.value = value;
      if (!defaultsApplied) {
        defaultsApplied = true;
        const available = value.signatures.filter(item => item.capability.available);
        const first =
          available.find(
            item => /ml.?dsa/i.test(item.selection.algorithm_id) && /65/.test(item.selection.parameter_set_id)
          ) ?? available[0];
        if (!selectedSignatures.value.length && first) selectedSignatures.value = [{ ...first.selection }];
        const key =
          value.key_establishments.find(item => item.available && item.expected_group === 'X25519MLKEM768') ??
          value.key_establishments.find(item => item.available);
        if (!selectedKeyEstablishmentIds.value.length && key)
          selectedKeyEstablishmentIds.value = [key.key_establishment_id];
      }
      if (datasetSource.value === 'existing') void makePreview();
    } catch (error) {
      if (!scope.signal.aborted) settingsError.value = message(error);
    } finally {
      if (optionsController === scope) optionsLoading.value = false;
    }
  }

  async function loadDatasets(page = datasetPage.value): Promise<void> {
    datasetsController?.abort();
    const scope = new AbortController();
    datasetsController = scope;
    datasetsLoading.value = true;
    datasetError.value = null;
    try {
      const value = await api.fetchDatasets(page, { signal: scope.signal });
      if (scope.signal.aborted) return;
      datasets.value = value.items;
      datasetPage.value = page;
      datasetTotal.value = value.total;
      for (const item of value.items) knownDatasets.value[item.dataset_id] = item;
    } catch (error) {
      if (!scope.signal.aborted) datasetError.value = message(error);
    } finally {
      if (datasetsController === scope) datasetsLoading.value = false;
    }
  }

  async function createBatches(counts: number[], namePrefix: string): Promise<boolean> {
    if (creating.value) return false;
    const fingerprint = JSON.stringify({
      counts: [...new Set(counts)].sort((a, b) => a - b),
      namePrefix: namePrefix.trim()
    });
    if (batchRequest?.fingerprint !== fingerprint)
      batchRequest = { fingerprint, client_request_id: crypto.randomUUID() };
    creating.value = true;
    datasetError.value = null;
    try {
      const value = await api.createManagedDatasets({
        control_contract_version: '1.1.0',
        client_request_id: batchRequest.client_request_id,
        counts: counts as (1 | 100 | 1000)[],
        name_prefix: namePrefix
      });
      for (const item of value.datasets) knownDatasets.value[item.dataset_id] = item;
      selectedDatasetIds.value = value.datasets.slice(0, 1).map(item => item.dataset_id);
      batchRequest = null;
      await loadDatasets(1);
      return true;
    } catch (error) {
      datasetError.value = message(error);
      if (error instanceof api.PqcControlError) batchRequest = null;
      return false;
    } finally {
      creating.value = false;
    }
  }

  async function removeDataset(id: string): Promise<void> {
    datasetError.value = null;
    try {
      const value = await api.deleteDataset(id);
      if (knownDatasets.value[id]) knownDatasets.value[id].deleted_at = value.deleted_at;
      selectedDatasetIds.value = selectedDatasetIds.value.filter(key => key !== id);
      await loadDatasets();
    } catch (error) {
      datasetError.value = message(error);
    }
  }

  async function makePreview(): Promise<void> {
    if (invalidSelection.value) return;
    previewController?.abort();
    const scope = new AbortController();
    previewController = scope;
    const revision = ++previewRevision;
    const snapshot = JSON.stringify(selection.value);
    previewLoading.value = true;
    settingsError.value = null;
    try {
      const value = await api.previewExperiment(selection.value, { signal: scope.signal });
      if (!scope.signal.aborted && revision === previewRevision && snapshot === JSON.stringify(selection.value))
        preview.value = value;
    } catch (error) {
      if (!scope.signal.aborted) settingsError.value = message(error);
    } finally {
      if (previewController === scope) previewLoading.value = false;
    }
  }

  async function submit(): Promise<string | null> {
    if (submitting.value || invalidSelection.value || !preview.value?.can_execute || !preview.value?.preview_hash)
      return null;
    submission ??= {
      ...selection.value,
      client_request_id: crypto.randomUUID(),
      preview_hash: preview.value.preview_hash
    };
    const scopeGeneration = generation;
    submitting.value = true;
    settingsError.value = null;
    try {
      const value = await api.createExperiment(submission);
      submission = null;
      if (scopeGeneration === generation) {
        await openGroup(value.experiment_id);
        await loadHistory();
      }
      return value.experiment_id;
    } catch (error) {
      settingsError.value = message(error);
      if (error instanceof api.PqcControlError) {
        submission = null;
        preview.value = null;
      }
      return null;
    } finally {
      submitting.value = false;
    }
  }

  /** F01 adapter: one data creation, authoritative preview, then legacy submit. */
  async function start(): Promise<string | null> {
    if (starting.value || invalidSelection.value) return null;
    starting.value = true;
    try {
      if (datasetSource.value === 'auto') {
        startPhase.value = '准备数据';
        if (!preparedAutoDatasetId) {
          if (!(await createBatches([100], datasetName.value))) return null;
          preparedAutoDatasetId = selectedDatasetIds.value[0] ?? null;
        }
        if (!preparedAutoDatasetId) return null;
        if (selectedDatasetIds.value[0] !== preparedAutoDatasetId) selectedDatasetIds.value = [preparedAutoDatasetId];
      }
      startPhase.value = '校验配置';
      // An unknown POST outcome must retry the exact saved request identity.
      if (!submission) await makePreview();
      if (!preview.value?.can_execute || !preview.value.preview_hash) return null;
      startPhase.value = '提交中';
      const id = await submit();
      if (id) preparedAutoDatasetId = null;
      return id;
    } finally {
      starting.value = false;
      startPhase.value = '开始实验';
    }
  }

  function selectDataset(id: string | null): void {
    datasetSource.value = id ? 'existing' : 'auto';
    selectedDatasetIds.value = id ? [id] : [];
    preparedAutoDatasetId = null;
  }

  const draftKey = 'ngcc-benchmark-f01-draft';
  function restoreDraft(): void {
    if (defaultsApplied) return;
    try {
      const raw: unknown = JSON.parse(localStorage.getItem(draftKey) ?? 'null');
      if (!raw || typeof raw !== 'object') return;
      const draft = raw as Record<string, unknown>;
      if (
        !['auto', 'existing'].includes(String(draft.source)) ||
        !Array.isArray(draft.signatures) ||
        !Array.isArray(draft.keys) ||
        !Array.isArray(draft.datasets)
      )
        return;
      if (
        !draft.signatures.every(
          item =>
            item &&
            typeof item === 'object' &&
            ['algorithm_id', 'parameter_set_id', 'implementation_id'].every(key => typeof item[key] === 'string')
        ) ||
        !draft.keys.every(item => typeof item === 'string') ||
        !draft.datasets.every(item => typeof item === 'string')
      )
        return;
      defaultsApplied = true;
      datasetSource.value = draft.source as 'auto' | 'existing';
      selectedSignatures.value = draft.signatures as AlgorithmSelection[];
      selectedKeyEstablishmentIds.value = draft.keys as string[];
      selectedDatasetIds.value = draft.datasets as string[];
      datasetName.value = typeof draft.name === 'string' ? draft.name.slice(0, 64) : '';
    } catch {
      /* Storage can be unavailable or contain an obsolete draft. */
    }
  }

  async function initializeSettings(): Promise<void> {
    restoreDraft();
    await Promise.all([loadOptions(), loadDatasets()]);
    await Promise.all(
      selectedDatasetIds.value.map(async id => {
        try {
          knownDatasets.value[id] = await api.fetchDatasetSummary(id);
        } catch {
          delete knownDatasets.value[id];
        }
      })
    );
    if (datasetSource.value === 'existing') await makePreview();
  }

  watch(
    [selection, datasetSource, datasetName],
    () => {
      if (starting.value) return;
      try {
        localStorage.setItem(
          draftKey,
          JSON.stringify({
            source: datasetSource.value,
            name: datasetName.value,
            datasets: datasetSource.value === 'existing' ? selectedDatasetIds.value : [],
            signatures: selectedSignatures.value,
            keys: selectedKeyEstablishmentIds.value
          })
        );
      } catch {
        /* Non-sensitive draft persistence is best effort. */
      }
    },
    { deep: true }
  );

  async function loadHistory(page = historyPage.value): Promise<void> {
    historyController?.abort();
    const scope = new AbortController();
    historyController = scope;
    try {
      const value = await api.fetchExperiments(page, { signal: scope.signal });
      if (!scope.signal.aborted) {
        history.value = value.items;
        historyPage.value = page;
        historyTotal.value = value.total;
      }
    } catch (error) {
      if (!scope.signal.aborted) groupError.value = message(error);
    }
  }

  async function refreshGroup(): Promise<void> {
    const id = selectedExperimentId.value;
    if (!id) return;
    const scopeGeneration = generation;
    const pageNumber = resultPage.value;
    const key = `${scopeGeneration}:${id}:${pageNumber}`;
    if (groupFlight) {
      if (groupFlightKey === key) return groupFlight;
      groupController?.abort();
      await groupFlight.catch(() => {});
      if (generation !== scopeGeneration || selectedExperimentId.value !== id || resultPage.value !== pageNumber)
        return;
    }
    const flight = readGroup(id, scopeGeneration, pageNumber);
    groupFlight = flight;
    groupFlightKey = key;
    try {
      await flight;
    } finally {
      if (groupFlight === flight) groupFlight = null;
    }
  }

  async function readGroup(id: string, scopeGeneration: number, pageNumber: number): Promise<void> {
    groupController?.abort();
    const scope = new AbortController();
    groupController = scope;
    groupLoading.value = true;
    groupError.value = null;
    if (timer) clearTimeout(timer);
    try {
      const [value, page] = await Promise.all([
        api.fetchExperiment(id, { signal: scope.signal }),
        api.fetchExperimentResults(id, pageNumber, { signal: scope.signal })
      ]);
      if (scope.signal.aborted || scopeGeneration !== generation) return;
      group.value = value;
      results.value = page;
      if (!TERMINAL.has(value.status) && value.status !== 'RECOVERY_REQUIRED')
        timer = setTimeout(() => void refreshGroup(), 5000);
    } catch (error) {
      if (!scope.signal.aborted && scopeGeneration === generation) {
        groupError.value = message(error);
        timer = setTimeout(() => void refreshGroup(), 5000);
      }
    } finally {
      if (groupController === scope) groupLoading.value = false;
    }
  }

  async function isChild(experimentId: string, runId: string): Promise<boolean> {
    const scope = new AbortController();
    membershipScopes.add(scope);
    try {
      if (selectedExperimentId.value === experimentId) {
        let pending = groupFlight;
        while (pending) {
          await pending;
          if (scope.signal.aborted) throw new DOMException('Membership read aborted', 'AbortError');
          pending = groupFlight;
        }
        if (
          group.value?.experiment_id === experimentId &&
          results.value?.items.some(item => item.run_materialized && item.planned_run_id === runId)
        )
          return true;
      }
      if (scope.signal.aborted) throw new DOMException('Membership read aborted', 'AbortError');
      return await api.isExperimentChild(experimentId, runId, { signal: scope.signal });
    } finally {
      membershipScopes.delete(scope);
    }
  }

  async function openGroup(id: string): Promise<void> {
    membershipScopes.forEach(scope => scope.abort());
    generation += 1;
    groupController?.abort();
    selectedExperimentId.value = id;
    selectedChildRunId.value = null;
    group.value = null;
    results.value = null;
    resultPage.value = 1;
    await refreshGroup();
  }

  async function setResultPage(page: number): Promise<void> {
    resultPage.value = page;
    results.value = null;
    await refreshGroup();
  }

  async function cancelGroup(): Promise<void> {
    if (!selectedExperimentId.value || cancelLoading.value) return;
    const id = selectedExperimentId.value;
    cancelLoading.value = true;
    try {
      await api.cancelExperiment(id);
      if (id === selectedExperimentId.value) await refreshGroup();
    } catch (error) {
      if (id === selectedExperimentId.value) groupError.value = message(error);
    } finally {
      cancelLoading.value = false;
    }
  }

  async function reuse(): Promise<void> {
    if (!group.value || submitting.value) return;
    const value = group.value.selection_snapshot;
    defaultsApplied = true;
    datasetSource.value = 'existing';
    selectedDatasetIds.value = [...value.dataset_ids];
    selectedSignatures.value = value.signatures.map(item => ({ ...item }));
    selectedKeyEstablishmentIds.value = [...value.key_establishment_ids];
    selectedScenarios.value = ['normal'];
    await Promise.all(
      value.dataset_ids.map(async id => {
        try {
          knownDatasets.value[id] = await api.fetchDatasetSummary(id);
        } catch {
          /* retain inaccessible selection and block submission */ delete knownDatasets.value[id];
        }
      })
    );
    await loadOptions();
  }

  function release(): void {
    suspended = true;
    previewRevision += 1;
    if (previewTimer) clearTimeout(previewTimer);
    membershipScopes.forEach(scope => scope.abort());
    generation += 1;
    [previewController, datasetsController, optionsController, groupController, historyController].forEach(scope =>
      scope?.abort()
    );
    if (timer) clearTimeout(timer);
    timer = null;
    previewLoading.value = false;
    datasetsLoading.value = false;
    optionsLoading.value = false;
    groupLoading.value = false;
  }
  return {
    datasetSource,
    datasetName,
    starting,
    startPhase,
    start,
    selectDataset,
    initializeSettings,
    isChild,
    selectedDatasetIds,
    previewDatasetId,
    selectedSignatures,
    selectedKeyEstablishmentIds,
    selectedScenarios,
    selectedExperimentId,
    selectedChildRunId,
    options,
    datasets,
    knownDatasets,
    datasetPage,
    datasetTotal,
    history,
    historyPage,
    historyTotal,
    preview,
    group,
    results,
    resultPage,
    optionsLoading,
    datasetsLoading,
    previewLoading,
    submitting,
    creating,
    groupLoading,
    cancelLoading,
    settingsError,
    datasetError,
    groupError,
    selection,
    invalidSelection,
    submitReason,
    loadOptions,
    loadDatasets,
    createBatches,
    removeDataset,
    makePreview,
    submit,
    loadHistory,
    openGroup,
    refreshGroup,
    setResultPage,
    cancelGroup,
    reuse,
    release
  };
});
