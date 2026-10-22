<script setup lang="ts">
import { computed, h, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { NButton, NPopconfirm, useThemeVars } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { AlgorithmSelection, DatasetSummary, SignatureOption } from '@/service/pqc/generated/contracts';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/legacy-experiment-store';
import { settingsMessages } from './experiment-settings-copy';

defineOptions({ name: 'PqcExperimentSettings' });
const props = withDefaults(defineProps<{ readOnly?: boolean }>(), { readOnly: false });

const emit = defineEmits<{ previewDataset: [id: string]; submitted: [id: string] }>();
const store = usePqcExperimentStore();
const { t } = useI18n({ useScope: 'local', messages: settingsMessages });
const theme = useThemeVars();
const showCreate = ref(false);
const showLibrary = ref(false);
const showPreview = ref(false);
const namePrefix = ref('');
const query = ref('');
const securityFilter = ref<string[]>([]);
const starting = ref(false);
const selectionChanged = ref(false);
let previewTimer: ReturnType<typeof setTimeout> | undefined;
let alive = true;

const busy = computed(() => props.readOnly || store.submitting || starting.value);
const colors = computed(() => ({
  '--s-surface': theme.value.cardColor,
  '--s-text': theme.value.textColor1,
  '--s-muted': theme.value.textColor3,
  '--s-border': theme.value.borderColor,
  '--s-tint': theme.value.tableHeaderColor,
  '--s-accent': theme.value.primaryColor
}));
const selectedKeys = computed(() => store.selectedSignatures.map(signatureKey));
const selectedDatasets = computed(() => store.selectedDatasetIds.map(id => ({ id, dataset: store.knownDatasets[id] })));
const filterOptions = computed(() => [
  ...new Map(
    (store.options?.signatures ?? []).map(item => [
      item.security_classification.classification_id,
      { label: item.security_classification.label, value: item.security_classification.classification_id }
    ])
  ).values()
]);
const visible = computed(() =>
  (store.options?.signatures ?? []).filter(item => {
    const matchesClass =
      !securityFilter.value.length || securityFilter.value.includes(item.security_classification.classification_id);
    return matchesClass && signatureKey(item.selection).toLowerCase().includes(query.value.trim().toLowerCase());
  })
);
const families = computed(() => [...new Set(visible.value.map(item => item.selection.algorithm_id))]);
const hasLegacyScenario = computed(() => store.selectedScenarios.some(value => value !== 'normal'));
const combinationCount = computed(
  () =>
    store.selectedDatasetIds.length *
    store.selectedSignatures.length *
    store.selectedKeyEstablishmentIds.length *
    store.selectedScenarios.length
);
const plannedRecords = computed(
  () =>
    store.selectedDatasetIds.reduce((sum, id) => sum + (store.knownDatasets[id]?.item_count ?? 0), 0) *
    store.selectedSignatures.length *
    store.selectedKeyEstablishmentIds.length *
    store.selectedScenarios.length
);
const ready = computed(() => !store.invalidSelection && store.preview?.can_execute && !!store.preview.preview_hash);

function familyItems(family: string): SignatureOption[] {
  return visible.value.filter(item => item.selection.algorithm_id === family);
}
function familyLeaves(family: string): SignatureOption[] {
  return familyItems(family).filter(item => item.capability.available);
}
function familyCount(family: string): number {
  return familyLeaves(family).filter(item => selectedKeys.value.includes(signatureKey(item.selection))).length;
}
function familyName(family: string): string {
  const names: Record<string, string> = {
    'ml-dsa': 'ML-DSA',
    'aigis-sig': 'Aigis-Sig',
    'aigis-sig-plus': 'Aigis-Sig+'
  };
  return names[family] ?? family.toUpperCase();
}
function signatureAvailable(sig: AlgorithmSelection): boolean {
  return !!store.options?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability
    .available;
}
function toggleSignature(sig: AlgorithmSelection, checked: boolean): void {
  if (busy.value) return;
  store.selectedSignatures = checked
    ? [...store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(sig)), { ...sig }]
    : store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(sig));
}
function toggleFamily(family: string, checked: boolean): void {
  for (const item of familyLeaves(family)) toggleSignature(item.selection, checked);
}
function toggleKey(id: string, checked: boolean): void {
  if (busy.value) return;
  store.selectedKeyEstablishmentIds = checked
    ? [...new Set([...store.selectedKeyEstablishmentIds, id])]
    : store.selectedKeyEstablishmentIds.filter(item => item !== id);
}
function removeSelection(id: string): void {
  if (!busy.value) store.selectedDatasetIds = store.selectedDatasetIds.filter(value => value !== id);
}
function viewDataset(id: string): void {
  store.previewDatasetId = id;
  showLibrary.value = false;
  emit('previewDataset', id);
}
function clearTimer(): void {
  if (previewTimer) clearTimeout(previewTimer);
  previewTimer = undefined;
}
async function refreshPreview(): Promise<void> {
  if (props.readOnly) return;
  clearTimer();
  if (alive && !store.invalidSelection && !store.previewLoading && !store.submitting) await store.makePreview();
}
async function create(): Promise<void> {
  if (props.readOnly) return;
  if (await store.createBatches([100], namePrefix.value)) {
    showCreate.value = false;
    namePrefix.value = '';
  }
}
async function submit(): Promise<void> {
  if (busy.value || store.invalidSelection || store.previewLoading) return;
  clearTimer();
  starting.value = true;
  selectionChanged.value = false;
  const fingerprint = JSON.stringify(store.selection);
  try {
    if (!ready.value) await refreshPreview();
    if (!alive) return;
    if (fingerprint !== JSON.stringify(store.selection)) {
      selectionChanged.value = true;
      return;
    }
    if (store.submitReason) return;
    const id = await store.submit();
    if (id && alive) emit('submitted', id);
  } finally {
    starting.value = false;
    if (alive && selectionChanged.value) previewTimer = setTimeout(() => void refreshPreview(), 350);
  }
}

const columns = computed<DataTableColumns<DatasetSummary>>(() => [
  { type: 'selection', disabled: () => busy.value },
  {
    title: t('datasetName'),
    key: 'display_name',
    minWidth: 185,
    render: row =>
      h('div', { class: 'dataset-table-name' }, [
        h('strong', row.display_name),
        h('small', `${t('records', { count: row.item_count })} · ${row.dataset_id.slice(0, 8)}`)
      ])
  },
  { title: t('datasetState'), key: 'state', width: 150, render: row => t(row.needs_freeze ? 'autoFreeze' : 'fixed') },
  { title: t('uses'), key: 'run_count', width: 80 },
  {
    title: t('actions'),
    key: 'actions',
    width: 170,
    render: row =>
      h('div', { class: 'dataset-table-actions' }, [
        h(
          NButton,
          { size: 'small', quaternary: true, onClick: () => viewDataset(row.dataset_id) },
          { default: () => t('viewData') }
        ),
        h(
          NPopconfirm,
          {
            positiveText: t('confirmDelete'),
            negativeText: t('cancel'),
            onPositiveClick: () => {
              if (!props.readOnly) return store.removeDataset(row.dataset_id);
            }
          },
          {
            default: () => t('deleteConfirm'),
            trigger: () =>
              h(
                NButton,
                { size: 'small', quaternary: true, type: 'error', disabled: busy.value },
                { default: () => t('removeDataset') }
              )
          }
        )
      ])
  }
]);

watch(
  [() => JSON.stringify(store.selection), () => store.options?.catalog_revision, () => store.invalidSelection],
  () => {
    clearTimer();
    selectionChanged.value = false;
    if (!alive || store.invalidSelection || busy.value || ready.value) return;
    previewTimer = setTimeout(() => void refreshPreview(), 350);
  },
  { immediate: true }
);
onActivated(() => {
  alive = true;
  clearTimer();
  if (!store.invalidSelection && !ready.value) previewTimer = setTimeout(() => void refreshPreview(), 350);
});
onDeactivated(() => {
  alive = false;
  clearTimer();
});
onBeforeUnmount(() => {
  alive = false;
  clearTimer();
});
</script>

<template>
  <div class="settings-page" :style="colors" data-testid="pqc-experiment-settings">
    <header class="settings-heading">
      <h2>{{ t('title') }}</h2>
      <p>{{ t('subtitle') }}</p>
    </header>
    <NAlert v-if="store.settingsError" type="error" class="settings-alert">{{ store.settingsError }}</NAlert>
    <NAlert v-if="store.datasetError" type="error" class="settings-alert">{{ store.datasetError }}</NAlert>
    <div class="settings-grid">
      <div class="settings-sections">
        <section class="settings-section" aria-labelledby="signature-title">
          <div class="section-heading">
            <span class="section-number" aria-hidden="true">01</span>
            <div class="section-description">
              <h3 id="signature-title">{{ t('signatureTitle') }}</h3>
              <p>{{ t('signatureHint') }}</p>
            </div>
            <span class="selection-count">{{ t('selectedCount', { count: selectedKeys.length }) }}</span>
          </div>
          <div class="signature-toolbar">
            <NInput
              v-model:value="query"
              clearable
              :placeholder="t('searchPlaceholder')"
              :aria-label="t('searchPlaceholder')"
            />
            <NSelect
              v-model:value="securityFilter"
              multiple
              clearable
              :max-tag-count="1"
              :placeholder="t('securityPlaceholder')"
              :aria-label="t('securityPlaceholder')"
              :options="filterOptions"
            />
            <NButton
              quaternary
              size="small"
              :disabled="busy"
              :loading="store.optionsLoading"
              @click="store.loadOptions()"
            >
              {{ t('refreshCapabilities') }}
            </NButton>
          </div>
          <div v-if="!store.options && store.optionsLoading" class="section-empty">
            <NSpin size="small" />
            <span>{{ t('capabilityLoading') }}</span>
          </div>
          <div v-else-if="!store.options" class="section-empty">
            <span>{{ t('capabilityUnavailable') }}</span>
          </div>
          <div v-else-if="!families.length" class="section-empty">
            <span>{{ t('noMatches') }}</span>
            <NButton
              size="small"
              @click="
                query = '';
                securityFilter = [];
              "
            >
              {{ t('resetFilters') }}
            </NButton>
          </div>
          <div class="algorithm-grid">
            <article
              v-for="family in families"
              :key="family"
              class="algorithm-card"
              :class="{ 'has-selection': familyCount(family) > 0 }"
            >
              <div class="algorithm-heading">
                <strong>{{ familyName(family) }}</strong>
                <NCheckbox
                  :checked="familyLeaves(family).length > 0 && familyCount(family) === familyLeaves(family).length"
                  :indeterminate="familyCount(family) > 0 && familyCount(family) < familyLeaves(family).length"
                  :disabled="busy || !familyLeaves(family).length"
                  :aria-label="`${familyName(family)} · ${t('selectFamily')}`"
                  @update:checked="checked => toggleFamily(family, checked)"
                >
                  <span class="family-count">{{ familyCount(family) }}/{{ familyLeaves(family).length }}</span>
                </NCheckbox>
              </div>
              <div v-for="item in familyItems(family)" :key="signatureKey(item.selection)" class="algorithm-option">
                <NCheckbox
                  class="algorithm-checkbox"
                  :data-testid="`pqc-signature-leaf-${item.selection.algorithm_id}-${item.selection.parameter_set_id}-${item.selection.implementation_id}`"
                  :checked="selectedKeys.includes(signatureKey(item.selection))"
                  :disabled="
                    busy || (!item.capability.available && !selectedKeys.includes(signatureKey(item.selection)))
                  "
                  @update:checked="checked => toggleSignature(item.selection, checked)"
                >
                  <span class="parameter-line">
                    <strong>{{ item.selection.parameter_set_id }}</strong>
                    <span class="implementation-chip">{{ item.selection.implementation_id }}</span>
                  </span>
                  <span class="classification-line">
                    {{ item.security_classification.label }}
                    <span v-if="!item.capability.available" class="unavailable-note">· {{ t('unavailable') }}</span>
                  </span>
                </NCheckbox>
                <details class="capability-detail">
                  <summary :aria-label="`${signatureKey(item.selection)} · ${t('capabilityDetails')}`">
                    {{ t('capabilityDetails') }}
                  </summary>
                  <dl>
                    <div>
                      <dt>{{ t('requested') }}</dt>
                      <dd>{{ item.capability.requested_implementation }}</dd>
                    </div>
                    <div>
                      <dt>{{ t('actual') }}</dt>
                      <dd>{{ item.capability.actual_implementation }}</dd>
                    </div>
                    <div>
                      <dt>{{ t('source') }}</dt>
                      <dd>{{ item.security_classification.source_ref ?? t('notRegistered') }}</dd>
                    </div>
                  </dl>
                  <code v-if="!item.capability.available">{{ item.capability.reason_code }}</code>
                </details>
              </div>
            </article>
          </div>
          <div v-if="selectedKeys.length" class="selection-tray">
            <div class="tray-heading">
              <span>{{ t('selectedSignatures') }}</span>
              <NButton
                data-testid="pqc-signatures-clear"
                size="tiny"
                quaternary
                :disabled="busy"
                @click="store.selectedSignatures = []"
              >
                {{ t('clear') }}
              </NButton>
            </div>
            <div class="selection-tags">
              <NTag
                v-for="sig in store.selectedSignatures"
                :key="signatureKey(sig)"
                size="small"
                :closable="!busy"
                :type="signatureAvailable(sig) ? 'default' : 'error'"
                @close="toggleSignature(sig, false)"
              >
                {{ familyName(sig.algorithm_id) }} {{ sig.parameter_set_id }} · {{ sig.implementation_id }}
                <span v-if="!signatureAvailable(sig)">· {{ t('invalid') }}</span>
              </NTag>
            </div>
            <p v-if="query || securityFilter.length" class="small-note">{{ t('hiddenSelections') }}</p>
          </div>
        </section>

        <section class="settings-section" aria-labelledby="tls-title">
          <div class="section-heading">
            <span class="section-number" aria-hidden="true">02</span>
            <div class="section-description">
              <h3 id="tls-title">{{ t('tlsTitle') }}</h3>
              <p>{{ t('tlsHint') }}</p>
            </div>
            <NButton
              data-testid="pqc-keys-clear"
              size="tiny"
              quaternary
              :disabled="busy"
              @click="store.selectedKeyEstablishmentIds = []"
            >
              {{ t('clear') }}
            </NButton>
          </div>
          <div class="tls-grid">
            <article
              v-for="item in store.options?.key_establishments ?? []"
              :key="item.key_establishment_id"
              class="tls-card"
              :class="{
                'has-selection': store.selectedKeyEstablishmentIds.includes(item.key_establishment_id),
                'is-unavailable': !item.available
              }"
            >
              <NCheckbox
                class="tls-checkbox"
                :data-testid="`pqc-ke-leaf-${item.key_establishment_id}`"
                :checked="store.selectedKeyEstablishmentIds.includes(item.key_establishment_id)"
                :disabled="
                  busy || (!item.available && !store.selectedKeyEstablishmentIds.includes(item.key_establishment_id))
                "
                @update:checked="checked => toggleKey(item.key_establishment_id, checked)"
              >
                <span class="tls-kind">{{ t(item.kem ? 'hybrid' : 'classical') }}</span>
                <strong class="tls-label">{{ item.label }}</strong>
              </NCheckbox>
              <div class="tls-group">{{ item.expected_group }}</div>
              <div class="tls-footer">
                <span>{{ item.security_classification.label }}</span>
                <span :class="item.available ? 'available-note' : 'unavailable-note'">
                  {{ t(item.available ? 'bindingVerified' : 'unavailable') }}
                </span>
              </div>
              <details class="capability-detail">
                <summary>{{ t('profileDetails') }}</summary>
                <dl>
                  <div>
                    <dt>Profile</dt>
                    <dd>{{ item.tls_profile_id }}</dd>
                  </div>
                  <div>
                    <dt>{{ t('authentication') }}</dt>
                    <dd>{{ item.tls_profile?.expected_cert_public_key_type ?? '—' }}</dd>
                  </div>
                </dl>
                <code v-if="!item.available">{{ item.reason_code }}</code>
              </details>
            </article>
          </div>
          <p v-if="!store.options?.key_establishments.length" class="small-note">{{ t('noTls') }}</p>
          <div
            v-if="
              store.selectedKeyEstablishmentIds.some(
                id => !store.options?.key_establishments.find(item => item.key_establishment_id === id)?.available
              )
            "
            class="selection-tags"
          >
            <template v-for="id in store.selectedKeyEstablishmentIds" :key="id">
              <NTag
                v-if="!store.options?.key_establishments.find(item => item.key_establishment_id === id)?.available"
                type="error"
                :closable="!busy"
                @close="toggleKey(id, false)"
              >
                {{ id }} · {{ t('invalid') }}
              </NTag>
            </template>
          </div>
        </section>

        <section class="settings-section" aria-labelledby="batch-title">
          <div class="section-heading">
            <span class="section-number" aria-hidden="true">03</span>
            <div class="section-description">
              <h3 id="batch-title">{{ t('batchTitle') }}</h3>
              <p>{{ t('batchHint') }}</p>
            </div>
            <span class="selection-count">{{ t('selectedCount', { count: store.selectedDatasetIds.length }) }}</span>
          </div>
          <div class="batch-actions">
            <NButton type="primary" secondary data-testid="pqc-dataset-add" :disabled="busy" @click="showCreate = true">
              {{ t('createBatch') }}
            </NButton>
            <NButton :disabled="busy" @click="showLibrary = true">{{ t('chooseExisting') }}</NButton>
            <NButton
              v-if="selectedDatasets.length"
              data-testid="pqc-dataset-clear"
              quaternary
              :disabled="busy"
              @click="store.selectedDatasetIds = []"
            >
              {{ t('clear') }}
            </NButton>
          </div>
          <div v-if="!selectedDatasets.length" class="dataset-empty">
            <strong>{{ t('noBatch') }}</strong>
            <p>{{ t('noBatchHint') }}</p>
          </div>
          <div
            v-for="entry in selectedDatasets"
            :key="entry.id"
            class="dataset-card"
            :class="{ 'dataset-invalid': !entry.dataset || entry.dataset.deleted_at }"
          >
            <div class="dataset-row">
              <div class="dataset-main">
                <strong>{{ entry.dataset?.display_name ?? entry.id }}</strong>
                <span v-if="entry.dataset && !entry.dataset.deleted_at">
                  {{ t('records', { count: entry.dataset.item_count }) }} ·
                  {{ t(entry.dataset.needs_freeze ? 'autoFreeze' : 'fixed') }}
                </span>
                <span v-else class="unavailable-note">{{ t('deleted') }}</span>
              </div>
              <NButton size="small" quaternary :disabled="busy" @click="removeSelection(entry.id)">
                {{ t('removeSelection') }}
              </NButton>
            </div>
            <details v-if="entry.dataset" class="capability-detail dataset-metadata">
              <summary>{{ t('datasetDetails') }}</summary>
              <dl>
                <div>
                  <dt>{{ t('seed') }}</dt>
                  <dd>{{ entry.dataset.seed }}</dd>
                </div>
                <div>
                  <dt>{{ t('generator') }}</dt>
                  <dd>{{ entry.dataset.generator_version }}</dd>
                </div>
                <div>
                  <dt>{{ t('digest') }}</dt>
                  <dd>
                    <code>{{ entry.dataset.dataset_digest ?? t('digestPending') }}</code>
                  </dd>
                </div>
              </dl>
              <NButton size="small" @click="viewDataset(entry.id)">{{ t('viewData') }}</NButton>
            </details>
          </div>
        </section>
      </div>

      <aside class="summary-panel" aria-labelledby="summary-title">
        <h3 id="summary-title">{{ t('summaryTitle') }}</h3>
        <div class="combination-stat" aria-live="polite">
          <strong>{{ combinationCount.toLocaleString() }}</strong>
          <span>{{ t('combinations') }}</span>
        </div>
        <dl class="summary-counts">
          <div>
            <dt>{{ t('signatureConfigs') }}</dt>
            <dd>{{ store.selectedSignatures.length }}</dd>
          </div>
          <div>
            <dt>{{ t('tlsConfigs') }}</dt>
            <dd>{{ store.selectedKeyEstablishmentIds.length }}</dd>
          </div>
          <div>
            <dt>{{ t('dataBatches') }}</dt>
            <dd>{{ store.selectedDatasetIds.length }}</dd>
          </div>
          <div v-if="hasLegacyScenario">
            <dt>{{ t('scenarioConfigs') }}</dt>
            <dd>{{ store.selectedScenarios.length }}</dd>
          </div>
          <div class="records-count">
            <dt>{{ t('plannedRecords') }}</dt>
            <dd>{{ plannedRecords.toLocaleString() }}</dd>
          </div>
        </dl>
        <div class="execution-flow">{{ t('pipeline') }}</div>
        <p class="small-note">{{ t('oneRun') }}</p>
        <div v-if="hasLegacyScenario" class="legacy-scenario">
          <p>{{ t('legacyScenario') }}</p>
          <NButton size="small" :disabled="busy" @click="store.selectedScenarios = ['normal']">
            {{ t('normalScenario') }}
          </NButton>
        </div>
        <div class="validation-state" :class="{ 'is-ready': ready }" role="status">
          <NSpin v-if="store.previewLoading" size="small" />
          <span v-else class="validation-dot" />
          <span>
            {{
              store.previewLoading
                ? t('checking')
                : ready
                  ? t('ready')
                  : (store.invalidSelection ?? (store.preview ? t('validationFailed') : t('pending')))
            }}
          </span>
        </div>
        <p v-if="selectionChanged" class="small-note">{{ t('selectionChanged') }}</p>
        <NAlert
          v-if="store.preview && !store.preview.can_execute"
          type="error"
          :show-icon="false"
          class="preview-errors"
        >
          <p v-for="(error, index) in store.preview.invalid_selections" :key="index">{{ error.message }}</p>
        </NAlert>
        <NButton
          data-testid="pqc-experiment-start"
          type="primary"
          size="large"
          block
          :disabled="
            !!store.invalidSelection ||
            busy ||
            store.previewLoading ||
            (store.preview !== null && !store.preview.can_execute)
          "
          :loading="store.submitting || starting"
          @click="submit"
        >
          {{ t('start') }}
          <span class="start-arrow" aria-hidden="true">→</span>
        </NButton>
        <div class="summary-actions">
          <NButton :disabled="!store.preview?.can_execute" size="small" text @click="showPreview = true">
            {{ t('previewTitle') }}
          </NButton>
          <NButton
            data-testid="pqc-experiment-preview"
            :disabled="!!store.invalidSelection || busy"
            :loading="store.previewLoading"
            size="small"
            text
            @click="refreshPreview"
          >
            {{ t('refreshPreview') }}
          </NButton>
        </div>
        <details class="policy-details">
          <summary>{{ t('policy') }}</summary>
          <dl>
            <div>
              <dt>{{ t('packetSize') }}</dt>
              <dd>{{ store.options?.fixed_policy.packet_size ?? '—' }}</dd>
            </div>
            <div>
              <dt>{{ t('threads') }}</dt>
              <dd>
                {{ store.options?.fixed_policy.threads ?? '—' }} / {{ store.options?.fixed_policy.concurrency ?? '—' }}
              </dd>
            </div>
            <div>
              <dt>{{ t('timeouts') }}</dt>
              <dd>
                {{ store.options?.fixed_policy.connect_timeout_s ?? '—' }} /
                {{ store.options?.fixed_policy.packet_timeout_s ?? '—' }} /
                {{ store.options?.fixed_policy.run_timeout_s ?? '—' }} s
              </dd>
            </div>
          </dl>
          <p>{{ t('connections') }}</p>
          <p class="small-note">{{ t('policyHint') }}</p>
        </details>
      </aside>
    </div>

    <NModal
      v-model:show="showLibrary"
      preset="card"
      :title="t('batchLibrary')"
      class="dataset-library-modal"
      style="width: min(880px, 94vw)"
    >
      <div class="library-toolbar">
        <p>{{ t('libraryHint') }}</p>
        <NButton size="small" :loading="store.datasetsLoading" @click="store.loadDatasets()">
          {{ t('refreshBatches') }}
        </NButton>
      </div>
      <NAlert v-if="store.datasetError" type="error" class="settings-alert">{{ store.datasetError }}</NAlert>
      <NDataTable
        remote
        size="small"
        :columns="columns"
        :data="store.datasets"
        :loading="store.datasetsLoading"
        :row-key="(row: DatasetSummary) => row.dataset_id"
        :checked-row-keys="store.selectedDatasetIds"
        :scroll-x="650"
        :pagination="{
          page: store.datasetPage,
          pageSize: 20,
          itemCount: store.datasetTotal,
          onUpdatePage: store.loadDatasets
        }"
        @update:checked-row-keys="
          keys => {
            if (!busy) store.selectedDatasetIds = keys.map(String);
          }
        "
      />
      <div class="library-footer">
        <span>{{ t('selectedCount', { count: store.selectedDatasetIds.length }) }}</span>
        <NButton type="primary" @click="showLibrary = false">{{ t('done') }}</NButton>
      </div>
    </NModal>

    <NModal
      v-model:show="showCreate"
      preset="card"
      :title="t('createTitle')"
      style="width: min(460px, 94vw)"
      :mask-closable="!store.creating"
      :closable="!store.creating"
    >
      <p class="create-description">{{ t('createHint') }}</p>
      <NInput
        v-model:value="namePrefix"
        :maxlength="64"
        :disabled="busy || store.creating"
        :placeholder="t('namePlaceholder')"
        :aria-label="t('namePlaceholder')"
      />
      <NAlert v-if="store.datasetError" type="error" class="settings-alert">{{ store.datasetError }}</NAlert>
      <NButton
        data-testid="pqc-dataset-create"
        type="primary"
        block
        class="create-submit"
        :disabled="busy || store.creating"
        :loading="store.creating"
        @click="create"
      >
        {{ t('createAction') }}
      </NButton>
    </NModal>

    <NModal v-model:show="showPreview" preset="card" :title="t('previewTitle')" style="width: min(860px, 94vw)">
      <div class="combination-list">
        <div v-for="item in store.preview?.cases ?? []" :key="item.ordinal" class="combination-row">
          <span class="combination-ordinal">{{ item.ordinal }}</span>
          <div>
            <strong>{{ signatureKey(item.signature.selection) }}</strong>
            <p>
              {{ item.key_establishment.label }} · {{ item.dataset.display_name }}
              <span v-if="item.scenario !== 'normal'">· {{ item.scenario }}</span>
            </p>
          </div>
        </div>
      </div>
    </NModal>
  </div>
</template>

<style scoped>
.settings-page {
  color: var(--s-text);
}
.settings-heading {
  margin-bottom: 24px;
}
.settings-heading h2 {
  margin: 0 0 7px;
  font-size: 23px;
  font-weight: 650;
  letter-spacing: -0.5px;
}
.settings-heading p,
.section-description p {
  margin: 0;
  color: var(--s-muted);
  font-size: 13px;
  line-height: 1.7;
}
.settings-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 286px;
  gap: 24px;
  align-items: start;
}
.settings-sections {
  display: grid;
  gap: 20px;
  min-width: 0;
}
.settings-section {
  padding: 24px;
  border: 1px solid var(--s-border);
  border-radius: 12px;
  background: var(--s-surface);
}
.section-heading {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 22px;
}
.section-number {
  flex: 0 0 32px;
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border: 1px solid var(--s-border);
  border-radius: 8px;
  color: var(--s-accent);
  font-size: 12px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.section-description {
  flex: 1;
  min-width: 0;
}
.section-description h3,
.summary-panel h3 {
  margin: 0 0 4px;
  font-size: 16px;
  font-weight: 650;
}
.selection-count {
  white-space: nowrap;
  font-size: 12px;
  color: var(--s-muted);
}
.signature-toolbar {
  display: grid;
  grid-template-columns: minmax(150px, 1fr) minmax(140px, 0.8fr) auto;
  align-items: center;
  gap: 10px;
  margin-bottom: 18px;
}
.algorithm-grid,
.tls-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.algorithm-card,
.tls-card {
  min-width: 0;
  border: 1px solid var(--s-border);
  border-radius: 9px;
  overflow: hidden;
  transition: border-color 160ms ease;
}
.has-selection {
  border-color: color-mix(in srgb, var(--s-accent) 65%, var(--s-border));
}
.algorithm-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 14px;
  background: var(--s-tint);
}
.algorithm-heading > strong {
  font-size: 13px;
  letter-spacing: 0.25px;
}
.family-count {
  font-size: 11px;
  color: var(--s-muted);
  font-variant-numeric: tabular-nums;
}
.algorithm-option {
  padding: 12px 14px 10px;
  border-top: 1px solid var(--s-border);
}
.algorithm-checkbox,
.tls-checkbox {
  width: 100%;
}
.algorithm-checkbox :deep(.n-checkbox__label),
.tls-checkbox :deep(.n-checkbox__label) {
  flex: 1;
  min-width: 0;
}
.parameter-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  line-height: 1.5;
}
.parameter-line strong {
  font-size: 13px;
  font-weight: 600;
}
.implementation-chip {
  color: var(--s-muted);
  font-size: 10px;
  background: var(--s-tint);
  border: 1px solid var(--s-border);
  padding: 1px 5px;
  border-radius: 4px;
}
.classification-line {
  display: block;
  margin-top: 3px;
  color: var(--s-muted);
  font-size: 11px;
}
.capability-detail {
  margin-top: 8px;
  color: var(--s-muted);
  font-size: 11px;
}
.capability-detail summary,
.policy-details summary {
  width: fit-content;
  cursor: pointer;
  border-radius: 3px;
}
.capability-detail summary:focus-visible,
.policy-details summary:focus-visible {
  outline: 2px solid var(--s-accent);
  outline-offset: 4px;
}
.capability-detail dl {
  margin: 10px 0;
}
.capability-detail dl > div {
  display: grid;
  grid-template-columns: 90px minmax(0, 1fr);
  gap: 6px;
  margin: 6px 0;
}
.capability-detail dt {
  color: var(--s-muted);
}
.capability-detail dd {
  margin: 0;
  color: var(--s-text);
  overflow-wrap: anywhere;
}
.capability-detail code {
  overflow-wrap: anywhere;
}
.selection-tray {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--s-border);
}
.tray-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
  color: var(--s-muted);
  font-size: 12px;
}
.selection-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}
.selection-tags :deep(.n-tag) {
  max-width: 100%;
  height: auto;
  min-height: 24px;
}
.selection-tags :deep(.n-tag__content) {
  white-space: normal;
  overflow-wrap: anywhere;
}
.small-note {
  margin: 9px 0 0;
  color: var(--s-muted);
  font-size: 11px;
  line-height: 1.75;
}
.tls-card {
  padding: 16px;
}
.tls-kind {
  display: block;
  color: var(--s-muted);
  font-size: 11px;
  line-height: 1.5;
}
.tls-label {
  display: block;
  margin-top: 3px;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
}
.tls-group {
  margin: 16px 0 12px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 13px;
  overflow-wrap: anywhere;
}
.tls-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 11px;
  color: var(--s-muted);
}
.available-note {
  color: #168365;
}
.unavailable-note {
  color: #bd6431;
}
.is-unavailable {
  background: var(--s-tint);
}
.batch-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 16px;
}
.dataset-empty {
  padding: 22px 16px;
  text-align: center;
  border: 1px dashed var(--s-border);
  border-radius: 8px;
  background: var(--s-tint);
}
.dataset-empty strong {
  font-size: 13px;
  font-weight: 500;
}
.dataset-empty p {
  margin: 7px 0 0;
  font-size: 12px;
  color: var(--s-muted);
}
.dataset-card {
  padding: 13px 16px;
  margin-top: 10px;
  border: 1px solid var(--s-border);
  border-radius: 8px;
}
.dataset-invalid {
  border-color: #c46d47;
}
.dataset-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.dataset-main {
  display: grid;
  gap: 4px;
  min-width: 0;
}
.dataset-main strong {
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.dataset-main > span {
  font-size: 11px;
  color: var(--s-muted);
}
.dataset-metadata {
  padding-top: 6px;
}
.summary-panel {
  position: sticky;
  top: 20px;
  border: 1px solid var(--s-border);
  border-radius: 12px;
  padding: 24px;
  background: var(--s-surface);
}
.summary-panel h3 {
  font-size: 14px;
}
.combination-stat {
  display: grid;
  gap: 5px;
  margin: 24px 0;
}
.combination-stat strong {
  font-size: 46px;
  line-height: 1;
  font-weight: 600;
  letter-spacing: -1.5px;
  color: var(--s-accent);
  font-variant-numeric: tabular-nums;
}
.combination-stat > span {
  font-size: 12px;
  color: var(--s-muted);
}
.summary-counts {
  margin: 0 0 20px;
}
.summary-counts > div {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 0;
  font-size: 12px;
}
.summary-counts dt {
  color: var(--s-muted);
}
.summary-counts dd {
  margin: 0;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.summary-counts .records-count {
  margin-top: 10px;
  padding-top: 13px;
  border-top: 1px solid var(--s-border);
}
.execution-flow {
  padding: 10px 8px;
  border-radius: 6px;
  text-align: center;
  background: var(--s-tint);
  font-size: 11px;
}
.validation-state {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  min-height: 38px;
  margin: 21px 0 12px;
  color: var(--s-muted);
  font-size: 11px;
  line-height: 1.7;
}
.validation-dot {
  flex: 0 0 6px;
  width: 6px;
  height: 6px;
  margin-top: 6px;
  border-radius: 50%;
  background: var(--s-muted);
}
.validation-state.is-ready {
  color: #168365;
}
.validation-state.is-ready .validation-dot {
  background: #168365;
}
.summary-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  margin-top: 14px;
}
.summary-actions :deep(.n-button) {
  font-size: 11px;
}
.start-arrow {
  margin-left: 13px;
}
.policy-details {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--s-border);
  color: var(--s-muted);
  font-size: 11px;
}
.policy-details dl > div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  margin: 9px 0;
}
.policy-details dd {
  margin: 0;
  text-align: right;
  color: var(--s-text);
}
.legacy-scenario {
  margin-top: 12px;
  padding: 10px;
  border: 1px solid var(--s-border);
  border-radius: 6px;
  font-size: 11px;
}
.legacy-scenario p {
  margin: 0 0 8px;
}
.settings-alert {
  margin-bottom: 16px;
}
.preview-errors {
  margin-bottom: 12px;
  font-size: 12px;
}
.preview-errors p {
  margin: 4px 0;
}
.section-empty {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 28px 4px;
  color: var(--s-muted);
  font-size: 12px;
}
.library-toolbar,
.library-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.library-toolbar {
  margin-bottom: 16px;
}
.library-toolbar p,
.library-footer > span {
  font-size: 12px;
}
.library-footer {
  margin-top: 20px;
}
:deep(.dataset-table-name) {
  display: grid;
  gap: 4px;
}
:deep(.dataset-table-name strong) {
  font-weight: 500;
}
:deep(.dataset-table-name small) {
  opacity: 0.6;
  font-size: 11px;
}
:deep(.dataset-table-actions) {
  display: flex;
  gap: 3px;
}
.create-description {
  margin: 0 0 20px;
  font-size: 13px;
  line-height: 1.8;
}
.create-submit {
  margin-top: 20px;
}
.combination-list {
  max-height: 60vh;
  overflow-y: auto;
}
.combination-row {
  display: flex;
  gap: 14px;
  padding: 13px 0;
  border-bottom: 1px solid #e2e7ef;
  font-size: 12px;
}
.combination-ordinal {
  flex: 0 0 24px;
  opacity: 0.5;
  font-variant-numeric: tabular-nums;
}
.combination-row strong {
  font-weight: 500;
}
.combination-row p {
  margin: 5px 0 0;
  opacity: 0.65;
}
@media (max-width: 1200px) {
  .settings-grid {
    grid-template-columns: minmax(0, 1fr) 256px;
    gap: 16px;
  }
  .settings-section,
  .summary-panel {
    padding: 18px;
  }
  .signature-toolbar {
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  }
  .signature-toolbar > :last-child {
    grid-column: 1 / -1;
    justify-self: end;
  }
  .algorithm-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 900px) {
  .settings-grid {
    grid-template-columns: 1fr;
  }
  .summary-panel {
    position: static;
  }
  .algorithm-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .combination-stat {
    margin: 18px 0;
  }
}
@media (max-width: 600px) {
  .settings-heading h2 {
    font-size: 20px;
  }
  .settings-section,
  .summary-panel {
    padding: 16px;
  }
  .section-heading {
    flex-wrap: wrap;
    gap: 9px;
  }
  .section-description {
    min-width: 160px;
  }
  .selection-count {
    margin-left: 41px;
  }
  .algorithm-grid,
  .tls-grid,
  .signature-toolbar {
    grid-template-columns: 1fr;
  }
  .batch-actions > :deep(.n-button) {
    max-width: 100%;
  }
  .library-toolbar {
    align-items: flex-start;
  }
  .dataset-row {
    align-items: flex-start;
  }
  .capability-detail dl > div {
    grid-template-columns: 74px minmax(0, 1fr);
  }
}
@media (prefers-reduced-motion: reduce) {
  .algorithm-card,
  .tls-card {
    transition: none;
  }
}
</style>
