/** Shared editable bench-1 draft and bounded reads; legacy history lives separately. */
import { computed, ref, watch } from 'vue';
import { defineStore } from 'pinia';
import { getToken } from '@/store/modules/auth/shared';
import type { AlgorithmSelection } from './generated/contracts';
import * as api from './benchmark-api';
import { PqcControlError } from './control-api';
import { contextualChoices, selectionIssues } from './tls-settings-state';
import type { SelectionIssue } from './tls-settings-state';

export const signatureKey = (value: AlgorithmSelection): string =>
  `${value.algorithm_id} / ${value.parameter_set_id} / ${value.implementation_id}`;
const message = (error: unknown): string => (error instanceof Error ? error.message : '请求失败');
const terminal = new Set(['completed', 'completed_with_failures', 'failed', 'cancelled', 'interrupted']);
export const usePqcExperimentStore = defineStore('pqc-benchmark', () => {
  const draftStorageKey = getToken() ? 'ngcc-pure-benchmark-draft' : 'ngcc-pure-benchmark-guest-draft';
  const datasetSource = ref<'auto' | 'existing'>('auto');
  const datasetName = ref('');
  const selectedDatasetIds = ref<string[]>([]);
  const selectedKeyEstablishmentIds = ref<string[]>([]);
  const selectedAuthenticationIds = ref<string[]>([]);
  const tlsMode = ref<'pure_pqc' | 'hybrid'>('hybrid');
  const tlsBackendId = ref('oqs-reference');
  const securityLevel = ref(0);
  const classicalGroup = ref('x25519');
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
  const optionsError = ref<string | null>(null);
  const datasetError = ref<string | null>(null);
  const preview = ref<api.Preview | null>(null);
  const previewLoading = ref(false);
  let previewRevision = 0;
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
  let initialized = false;
  let restored = false;
  let groupScope: AbortController | null = null;
  let sampleScope: AbortController | null = null;
  let sampleReadKey = '';
  let pollTimer: ReturnType<typeof setTimeout> | null = null;
  let pendingGroupRead: { key: string; promise: Promise<void> } | null = null;
  let requestedGroupId: string | null = null;
  let groupRetryAt = 0;
  let groupRetryDelay = 0;
  let pending: { id: string; fingerprint: string; draft: api.Draft } | null = null;
  const transfer = ref<api.TransferWorkload | null>(null);
  const workload = computed(() => {
    const value = transfer.value;
    if (!value) return null;
    return {
      ...value,
      item_count: value.request_count * value.items_per_request,
      cycle_timeout_s: value.connection_policy === 'fixed_keepalive_pool' ? 120 : 60
    };
  });
  function setTransfer(value: api.TransferWorkload | null): void {
    transfer.value = value ? { ...value } : null;
    selectDataset(null);
    if (value) selectedNetworkIds.value = ['local'];
  }
  const draft = computed<api.Draft>(() => ({
    spec_version: workload.value ? 'bench-5' : 'bench-3',
    ...(transfer.value ? { workload: { ...transfer.value } } : {}),
    tls_mode: tlsMode.value,
    tls_backend_id: tlsBackendId.value,
    security_level: securityLevel.value,
    classical_group: tlsMode.value === 'hybrid' ? classicalGroup.value : null,
    dataset: {
      source: datasetSource.value,
      dataset_id: datasetSource.value === 'existing' ? (selectedDatasetIds.value[0] ?? null) : null
    },
    key_establishment_ids: [...selectedKeyEstablishmentIds.value],
    tls_authentication_ids: [...selectedAuthenticationIds.value],
    network_profile_ids: [...selectedNetworkIds.value],
    repetitions: repetitions.value
  }));
  const caseCount = computed(
    () =>
      selectedKeyEstablishmentIds.value.length *
      selectedAuthenticationIds.value.length *
      selectedNetworkIds.value.length
  );
  const workloadBudget = computed(() => {
    const profile = workload.value;
    if (!profile) return null;
    const limits = options.value?.workload_limits ?? { requests: 40000, deadline_seconds: 3600 };
    const maxCycles = Math.min(
      options.value?.limits?.repeats ?? 1000,
      Math.floor(limits.requests / profile.request_count),
      Math.floor(limits.deadline_seconds / profile.cycle_timeout_s)
    );
    const cycles = caseCount.value * repetitions.value;
    return {
      requests: cycles * profile.request_count,
      deadlineSeconds: cycles * profile.cycle_timeout_s,
      exceeded: cycles > maxCycles,
      maxCycles,
      requestLimit: limits.requests,
      deadlineLimitSeconds: limits.deadline_seconds,
      maxRepetitions: caseCount.value
        ? Math.min(
            100,
            options.value?.limits?.repetitions ?? 100,
            Math.floor((options.value?.limits?.repeats ?? 1000) / caseCount.value),
            Math.floor(maxCycles / caseCount.value)
          )
        : 0
    };
  });
  const tlsBackend = computed(() => options.value?.tls_backends?.find(item => item.id === tlsBackendId.value));
  const signatureChoices = computed(() =>
    contextualChoices(
      tlsBackend.value?.tls_authentications ?? options.value?.signatures ?? [],
      tlsMode.value,
      classicalGroup.value,
      securityLevel.value
    )
  );
  const kemChoices = computed(() =>
    contextualChoices(
      tlsBackend.value?.key_establishments ?? options.value?.key_establishments ?? [],
      tlsMode.value,
      classicalGroup.value,
      securityLevel.value
    )
  );
  const networkChoices = computed(() => {
    const supported = tlsBackend.value?.network_profile_ids;
    return (options.value?.network_profiles ?? []).map(item => {
      if (workload.value && item.id !== 'local')
        return { ...item, available: false, reason: '该传输当前仅支持本地网络' };
      return supported && !supported.includes(item.id)
        ? { ...item, available: false, reason: '该 TLS 后端未开放此网络条件' }
        : item;
    });
  });
  function selectBackend(id: string): void {
    tlsBackendId.value = id;
    const backend = tlsBackend.value;
    if (!backend?.available) return;
    if (backend.modes?.length && !backend.modes.includes(tlsMode.value)) tlsMode.value = backend.modes[0]!;
  }
  const datasetDescription = computed(() => {
    if (datasetSource.value === 'auto') return `提交时自动生成 · ${workload.value?.item_count ?? 100} 条消息`;
    const item = knownDatasets.value[selectedDatasetIds.value[0] ?? ''];
    if (!item) return selectedDatasetIds.value.length ? '上次选择的数据 · 开始时检查' : '尚未选择测试数据';
    return `${item.display_name} · ${item.item_count}条${item.deleted_at ? ' · 已删除' : ''}`;
  });
  const invalidSelections = computed(() => [
    ...selectionIssues(selectedAuthenticationIds.value, signatureChoices.value, 'signature'),
    ...selectionIssues(selectedKeyEstablishmentIds.value, kemChoices.value, 'kem'),
    ...selectionIssues(selectedNetworkIds.value, networkChoices.value, 'network')
  ]);
  const blockingIssues = computed<SelectionIssue[]>(() => {
    const issues: SelectionIssue[] = [];
    const add = (dimension: SelectionIssue['dimension'], text: string): void => {
      issues.push({ dimension, label: '', message: text });
    };
    if (optionsLoading.value) add('protocol', '正在读取算法目录，请稍候');
    else if (optionsError.value)
      add('protocol', options.value ? '刷新失败，当前为上次目录，请重新读取' : '算法目录加载失败，请重试');
    else if (!options.value) add('protocol', '正在加载算法目录');
    if (!options.value) return issues;
    const limits = options.value.limits;
    const validLimits =
      limits && [limits.cases, limits.repeats, limits.repetitions].every(value => Number.isInteger(value) && value > 0);
    if (!validLimits) add('protocol', '目录未提供有效实验限额，请刷新算法目录');
    const maxRepetitions = validLimits ? Math.min(100, limits.repetitions) : 100;
    if (!Number.isInteger(repetitions.value) || repetitions.value < 1 || repetitions.value > maxRepetitions)
      add('dataset', `重复次数须为1至${maxRepetitions}的整数，请编辑 TLS 测试方法`);
    if (!selectedAuthenticationIds.value.length) add('signature', '请选择至少一个签名参数集');
    if (!selectedKeyEstablishmentIds.value.length) add('kem', '请选择至少一个 KEM 参数集');
    if (!selectedNetworkIds.value.length) add('network', '请选择至少一种网络条件');
    if (validLimits && caseCount.value > limits.cases)
      add('limit', `候选组合超出${caseCount.value - limits.cases}组（上限${limits.cases}），请减少参数集或网络`);
    const calls = caseCount.value * repetitions.value;
    if (validLimits && calls > limits.repeats && !workload.value)
      add(
        'limit',
        `总调用数超出${calls - limits.repeats}次（上限${limits.repeats}），减少参数集/网络或在测试方法降低重复次数`
      );
    const dataset = knownDatasets.value[selectedDatasetIds.value[0] ?? ''];
    const datasetMatches =
      !dataset ||
      (!transfer.value
        ? !dataset.workload_profile
        : !!dataset.workload_profile &&
          Object.entries(transfer.value).every(
            ([key, value]) => dataset.workload_profile?.[key as keyof api.TransferWorkload] === value
          ));
    if (
      datasetSource.value === 'existing' &&
      (selectedDatasetIds.value.length !== 1 ||
        dataset?.deleted_at ||
        !datasetMatches ||
        (dataset && dataset.item_count !== (workload.value?.item_count ?? 100)))
    )
      add('dataset', workload.value ? '请选择一份有效的传输测试数据' : '请选择一份有效的 100 条协议测试数据');
    const budget = workloadBudget.value;
    if (budget?.exceeded)
      add(
        'limit',
        `超出传输预算：当前 ${calls.toLocaleString()} / ${budget.maxCycles.toLocaleString()} 个完整周期、${budget.requests.toLocaleString()} / ${budget.requestLimit.toLocaleString()} 次 HTTP 请求、${budget.deadlineSeconds.toLocaleString()} / ${budget.deadlineLimitSeconds.toLocaleString()} 秒周期截止时间预算。${
          budget.maxRepetitions > 0
            ? `当前组合每组最多采样 ${budget.maxRepetitions} 次。`
            : `即使每组采样 1 次也超限，请将算法与网络组合减少至 ${budget.maxCycles} 个以内。`
        }`
      );
    const backend = tlsBackend.value;
    if (!backend?.available) add('protocol', backend?.reason || '所选 TLS 库不在可用目录中');
    else if (backend.modes && !backend.modes.includes(tlsMode.value)) add('protocol', '所选 TLS 库未开放此协议模式');
    const profile = workload.value;
    if (
      profile &&
      (![profile.item_bytes, profile.request_count, profile.items_per_request, profile.pool_size].every(
        value => Number.isInteger(value) && value >= 1
      ) ||
        profile.item_bytes > 3072 ||
        profile.items_per_request > 100 ||
        profile.item_count > 2000 ||
        profile.pool_size > Math.min(8, profile.request_count) ||
        (profile.connection_policy !== 'fixed_keepalive_pool' && profile.pool_size !== 1) ||
        (profile.connection_policy === 'fresh' && profile.request_count !== 1))
    )
      add('dataset', '传输参数超出范围。每周期最多 2,000 条消息、每条最多 3,072 B、每请求最多 100 条。');
    if (
      backend?.verified_pairs &&
      selectedKeyEstablishmentIds.value.some(kem =>
        selectedAuthenticationIds.value.some(
          auth =>
            !backend.verified_pairs?.some(
              item => item.key_establishment_id === kem && item.tls_authentication_id === auth
            )
        )
      )
    )
      add('protocol', '所选 KEM 与签名组合尚未通过该 TLS 后端的握手验证');
    issues.push(...invalidSelections.value);
    return issues;
  });
  const runtimeNotices = computed(() =>
    [
      ...signatureChoices.value.filter(item => selectedAuthenticationIds.value.includes(item.id)),
      ...kemChoices.value.filter(item => selectedKeyEstablishmentIds.value.includes(item.id))
    ].filter(item => item.available && item.runtime_issue)
  );
  const submitReason = computed(() => blockingIssues.value[0]?.message ?? null);
  function removeInvalidSelections(): void {
    if (starting.value || optionsLoading.value || !options.value) return;
    selectedAuthenticationIds.value = selectedAuthenticationIds.value.filter(
      id => !invalidSelections.value.some(item => item.dimension === 'signature' && item.id === id)
    );
    selectedKeyEstablishmentIds.value = selectedKeyEstablishmentIds.value.filter(
      id => !invalidSelections.value.some(item => item.dimension === 'kem' && item.id === id)
    );
    selectedNetworkIds.value = selectedNetworkIds.value.filter(
      id => !invalidSelections.value.some(item => item.dimension === 'network' && item.id === id)
    );
  }
  async function makePreview(): Promise<void> {
    if (submitReason.value || starting.value || previewLoading.value) return;
    const revision = ++previewRevision;
    previewLoading.value = true;
    settingsError.value = null;
    try {
      const value = await api.preview(draft.value);
      if (revision === previewRevision) preview.value = value;
    } catch (error) {
      if (revision === previewRevision) settingsError.value = message(error);
    } finally {
      if (revision === previewRevision) previewLoading.value = false;
    }
  }
  watch(
    draft,
    () => {
      ++previewRevision;
      preview.value = null;
      previewLoading.value = false;
      if (!starting.value) pending = null;
      // An unresolved restored ID does not yet identify its protocol version.
      if (datasetSource.value === 'existing' && !knownDatasets.value[selectedDatasetIds.value[0] ?? '']) return;
      try {
        localStorage.setItem(draftStorageKey, JSON.stringify(draft.value));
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
  function initializeBusiness(): void {
    activateReadOnly();
    if (!initialized) {
      initialized = true;
      try {
        const saved = JSON.parse(localStorage.getItem(draftStorageKey) ?? 'null') as api.Draft | null;
        if (
          (saved?.spec_version === 'bench-1' ||
            saved?.spec_version === 'bench-2' ||
            saved?.spec_version === 'bench-3' ||
            saved?.spec_version === 'bench-5') &&
          Array.isArray(saved.key_establishment_ids) &&
          Array.isArray(saved.tls_authentication_ids) &&
          Array.isArray(saved.network_profile_ids)
        ) {
          restored = true;
          transfer.value = saved.workload ?? null;
          datasetSource.value = saved.dataset.source;
          selectedDatasetIds.value = saved.dataset.dataset_id ? [saved.dataset.dataset_id] : [];
          selectedKeyEstablishmentIds.value = saved.key_establishment_ids;
          selectedAuthenticationIds.value = saved.tls_authentication_ids;
          selectedNetworkIds.value = saved.network_profile_ids;
          repetitions.value = saved.repetitions;
          tlsMode.value = saved.tls_mode ?? 'hybrid';
          tlsBackendId.value = saved.tls_backend_id ?? 'oqs-reference';
          securityLevel.value = saved.security_level ?? 0;
          classicalGroup.value = saved.classical_group ?? 'x25519';
        }
      } catch {
        /* obsolete draft */
      }
    }
  }
  async function initializeSettings(refresh = false): Promise<void> {
    initializeBusiness();
    if (starting.value || optionsLoading.value || (options.value && !refresh)) return;
    optionsLoading.value = true;
    optionsError.value = null;
    try {
      const firstCatalog = !options.value;
      options.value = await api.options();
      if (firstCatalog && !restored && !selectedKeyEstablishmentIds.value.length)
        selectedKeyEstablishmentIds.value = ['ke-nist-mlkem768'];
      if (firstCatalog && !restored && !selectedAuthenticationIds.value.length)
        selectedAuthenticationIds.value = ['auth-nist-mldsa65'];
    } catch (error) {
      optionsError.value = message(error);
    } finally {
      optionsLoading.value = false;
    }
  }
  function reuseGroup(): void {
    if (!group.value || starting.value) return;
    activateReadOnly();
    const config = group.value.config;
    tlsMode.value = config.draft.tls_mode ?? 'hybrid';
    tlsBackendId.value = config.draft.tls_backend_id ?? 'oqs-reference';
    securityLevel.value = config.draft.security_level ?? 0;
    classicalGroup.value = config.draft.classical_group ?? 'x25519';
    selectedKeyEstablishmentIds.value = [...config.draft.key_establishment_ids];
    selectedAuthenticationIds.value = [...config.draft.tls_authentication_ids];
    selectedNetworkIds.value = [...config.draft.network_profile_ids];
    repetitions.value = config.draft.repetitions;
    knownDatasets.value[config.dataset.dataset_id] = { ...config.dataset };
    transfer.value = config.draft.workload ? { ...config.draft.workload } : null;
    selectDataset(config.dataset.dataset_id);
    // Do not restore an older persisted draft over this explicitly chosen group.
    initialized = true;
  }
  async function start(verifyOnly = false): Promise<string | null> {
    if (starting.value || submitReason.value) return null;
    starting.value = true;
    startPhase.value = '提交中';
    settingsError.value = null;
    try {
      const datasetId = selectedDatasetIds.value[0];
      if (datasetSource.value === 'existing' && datasetId && !knownDatasets.value[datasetId]) {
        startPhase.value = '读取测试数据';
        const value = await api.dataset(datasetId);
        knownDatasets.value[datasetId] = value.metadata;
      }
      if (submitReason.value) {
        settingsError.value = submitReason.value;
        return null;
      }
      startPhase.value = '提交中';
      const fingerprint = JSON.stringify(verifyOnly ? { ...draft.value, repetitions: 1 } : draft.value);
      if (!pending || pending.fingerprint !== fingerprint)
        pending = { id: crypto.randomUUID(), fingerprint, draft: JSON.parse(fingerprint) as api.Draft };
      const value = await api.create(pending.id, pending.draft);
      pending = null;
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
    const previousId = requestedGroupId ?? group.value?.group_id;
    if (previousId && previousId !== id) {
      groupScope?.abort();
      sampleScope?.abort();
      group.value = null;
      samplePage.value = null;
      groupRetryAt = 0;
      groupRetryDelay = 0;
      baselineCaseId.value = null;
      sampleCaseId.value = null;
    }
    requestedGroupId = id;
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
      // A slow or failed sample page must never hold the live progress snapshot.
      void readSamples(id, page);
      const value = await api.group(id, { signal: scope.signal }, baselineCaseId.value);
      if (scope.signal.aborted || !active) return;
      group.value = value;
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
  async function readSamples(id: string, page: number): Promise<void> {
    const key = JSON.stringify([id, page, sampleCaseId.value]);
    if (sampleReadKey === key && sampleScope && !sampleScope.signal.aborted) return;
    sampleScope?.abort();
    const scope = new AbortController();
    sampleScope = scope;
    sampleReadKey = key;
    try {
      const value = await api.samples(id, page, { signal: scope.signal }, sampleCaseId.value);
      if (!scope.signal.aborted && active) samplePage.value = value;
    } catch (error) {
      if (!scope.signal.aborted && active) groupError.value = message(error);
    } finally {
      if (sampleScope === scope) sampleReadKey = '';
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
    groupScope?.abort();
    sampleScope?.abort();
    if (pollTimer) clearTimeout(pollTimer);
  }
  function activateReadOnly(): void {
    active = true;
    groupScope?.abort();
    sampleScope?.abort();
    if (pollTimer) clearTimeout(pollTimer);
  }
  return {
    datasetSource,
    datasetName,
    selectedDatasetIds,
    selectedKeyEstablishmentIds,
    selectedAuthenticationIds,
    tlsMode,
    tlsBackendId,
    selectBackend,
    securityLevel,
    classicalGroup,
    signatureChoices,
    kemChoices,
    networkChoices,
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
    optionsError,
    datasetDescription,
    workload,
    transfer,
    setTransfer,
    workloadBudget,
    invalidSelections,
    blockingIssues,
    runtimeNotices,
    removeInvalidSelections,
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
    initializeBusiness,
    reuseGroup,
    start,
    loadHistory,
    openGroup,
    cancelGroup,
    release,
    activateReadOnly
  };
});
