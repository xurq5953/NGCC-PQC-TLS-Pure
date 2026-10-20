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

  const selection = computed<ExperimentSelection>(() => ({
    control_contract_version: '1.1.0',
    dataset_ids: [...selectedDatasetIds.value],
    signatures: selectedSignatures.value.map(value => ({ ...value })),
    key_establishment_ids: [...selectedKeyEstablishmentIds.value],
    scenarios: [...selectedScenarios.value]
  }));
  const invalidSelection = computed(() => {
    if (!options.value) return '实验能力尚未加载';
    if (
      !selectedDatasetIds.value.length ||
      !selectedSignatures.value.length ||
      !selectedKeyEstablishmentIds.value.length ||
      !selectedScenarios.value.length
    )
      return '请勾选批次、签名参数、密钥建立配置和场景';
    if (selectedDatasetIds.value.some(id => !knownDatasets.value[id] || knownDatasets.value[id].deleted_at))
      return '已选批次已删除或不可访问，请修正选择';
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
    if (selectedScenarios.value.some(id => !options.value?.scenarios.find(item => item.id === id)?.available))
      return '已选场景不可用，请修正选择';
    return null;
  });
  const submitReason = computed(
    () =>
      invalidSelection.value ?? (preview.value?.can_execute && preview.value.preview_hash ? null : '请先预览全部组合')
  );

  watch(
    selection,
    () => {
      previewController?.abort();
      preview.value = null;
      previewLoading.value = false;
      submission = null;
    },
    { deep: true, flush: 'sync' }
  );

  async function loadOptions(): Promise<void> {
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
      selectedDatasetIds.value = [
        ...new Set([...selectedDatasetIds.value, ...value.datasets.map(item => item.dataset_id)])
      ];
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
    if (previewLoading.value || invalidSelection.value) return;
    previewController?.abort();
    const scope = new AbortController();
    previewController = scope;
    previewLoading.value = true;
    settingsError.value = null;
    try {
      const value = await api.previewExperiment(selection.value, { signal: scope.signal });
      if (!scope.signal.aborted) preview.value = value;
    } catch (error) {
      if (!scope.signal.aborted) settingsError.value = message(error);
    } finally {
      if (previewController === scope) previewLoading.value = false;
    }
  }

  async function submit(): Promise<string | null> {
    if (submitting.value || submitReason.value || !preview.value?.preview_hash) return null;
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
    selectedDatasetIds.value = [...value.dataset_ids];
    selectedSignatures.value = value.signatures.map(item => ({ ...item }));
    selectedKeyEstablishmentIds.value = [...value.key_establishment_ids];
    selectedScenarios.value = [...value.scenarios];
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
