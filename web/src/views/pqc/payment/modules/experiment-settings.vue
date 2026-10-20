<script setup lang="ts">
import { computed, h, ref } from 'vue';
import { NButton, NText } from 'naive-ui';
import type { DataTableColumns } from 'naive-ui';
import type { AlgorithmSelection, DatasetSummary } from '@/service/pqc/generated/contracts';
import { signatureKey, usePqcExperimentStore } from '@/service/pqc/experiment-store';

const store = usePqcExperimentStore();
const emit = defineEmits<{ previewDataset: [id: string]; submitted: [id: string] }>();
const showCreate = ref(false);
const counts = ref<number[]>([100]);
const namePrefix = ref('');
const securityFilter = ref<string | null>(null);
const columns: DataTableColumns<DatasetSummary> = [
  { type: 'selection' },
  {
    title: '批次',
    key: 'display_name',
    render: row => h('div', [h('strong', row.display_name), h('div', row.dataset_id.slice(0, 8))])
  },
  { title: '记录数', key: 'item_count', width: 80 },
  { title: '状态', key: 'state', render: row => (row.needs_freeze ? '开始实验时自动固化' : '已固化') },
  { title: '使用次数', key: 'run_count', width: 90 },
  { title: '摘要', key: 'dataset_digest', render: row => row.dataset_digest?.slice(0, 12) ?? '预览时计算' },
  { title: '创建时间', key: 'created_at' },
  {
    title: '操作',
    key: 'actions',
    render: row =>
      h('div', { class: 'flex gap-2' }, [
        h(
          NButton,
          {
            size: 'small',
            onClick: () => {
              store.previewDatasetId = row.dataset_id;
              emit('previewDataset', row.dataset_id);
            }
          },
          { default: () => '查看' }
        ),
        h(
          NButton,
          {
            size: 'small',
            type: 'error',
            disabled: store.submitting,
            onClick: () => void store.removeDataset(row.dataset_id)
          },
          { default: () => '删除' }
        )
      ])
  }
];
const filterOptions = computed(() => [
  ...new Map(
    (store.options?.signatures ?? []).map(item => [
      item.security_classification.classification_id,
      { label: item.security_classification.label, value: item.security_classification.classification_id }
    ])
  ).values()
]);
const visible = computed(() =>
  (store.options?.signatures ?? []).filter(
    item => !securityFilter.value || item.security_classification.classification_id === securityFilter.value
  )
);
const families = computed(() => [...new Set(visible.value.map(item => item.selection.algorithm_id))]);
const selectedKeys = computed(() => store.selectedSignatures.map(signatureKey));
function familyLeaves(family: string) {
  return visible.value.filter(item => item.selection.algorithm_id === family && item.capability.available);
}
function familyCount(family: string) {
  return familyLeaves(family).filter(item => selectedKeys.value.includes(signatureKey(item.selection))).length;
}
function toggleSignature(sig: AlgorithmSelection, checked: boolean): void {
  store.selectedSignatures = checked
    ? [...store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(sig)), { ...sig }]
    : store.selectedSignatures.filter(item => signatureKey(item) !== signatureKey(sig));
}
function toggleFamily(family: string, checked: boolean): void {
  for (const item of familyLeaves(family)) toggleSignature(item.selection, checked);
}
function toggleKey(id: string, checked: boolean): void {
  store.selectedKeyEstablishmentIds = checked
    ? [...new Set([...store.selectedKeyEstablishmentIds, id])]
    : store.selectedKeyEstablishmentIds.filter(item => item !== id);
}
async function create(): Promise<void> {
  if (await store.createBatches(counts.value, namePrefix.value)) showCreate.value = false;
}
async function submit(): Promise<void> {
  const id = await store.submit();
  if (id) emit('submitted', id);
}
</script>

<template>
  <NCard title="实验设置" class="mb-4" data-testid="pqc-experiment-settings">
    <p class="mb-4">新增或勾选可复用批次，选择业务签名与 TLS 密钥建立参数，再预览全部组合。仅生成模拟付款指令。</p>
    <NAlert v-if="store.settingsError" type="error" class="mb-3">{{ store.settingsError }}</NAlert>
    <NAlert v-if="store.datasetError" type="error" class="mb-3">{{ store.datasetError }}</NAlert>
    <section>
      <div class="mb-3 flex flex-wrap items-center gap-3">
        <h2>实验批次</h2>
        <NTag>已选 {{ store.selectedDatasetIds.length }} 个（跨页保留）</NTag>
        <NButton data-testid="pqc-dataset-add" :disabled="store.submitting" @click="showCreate = true">
          新增批次
        </NButton>
        <NButton data-testid="pqc-dataset-clear" :disabled="store.submitting" @click="store.selectedDatasetIds = []">
          清空批次选择
        </NButton>
        <NButton :loading="store.datasetsLoading" @click="store.loadDatasets()">刷新批次</NButton>
      </div>
      <NDataTable
        remote
        :columns="columns"
        :data="store.datasets"
        :loading="store.datasetsLoading"
        :row-key="(row: DatasetSummary) => row.dataset_id"
        :checked-row-keys="store.selectedDatasetIds"
        :scroll-x="1000"
        :pagination="{
          page: store.datasetPage,
          pageSize: 20,
          itemCount: store.datasetTotal,
          onUpdatePage: store.loadDatasets
        }"
        @update:checked-row-keys="keys => (store.selectedDatasetIds = keys.map(String))"
      />
      <div class="my-3 flex flex-wrap gap-2">
        <NTag
          v-for="id in store.selectedDatasetIds"
          :key="id"
          closable
          :type="store.knownDatasets[id]?.deleted_at || !store.knownDatasets[id] ? 'error' : 'default'"
          @close="store.selectedDatasetIds = store.selectedDatasetIds.filter(value => value !== id)"
        >
          {{ store.knownDatasets[id]?.display_name ?? id
          }}{{ store.knownDatasets[id]?.deleted_at || !store.knownDatasets[id] ? ' · 已删除/不可访问' : '' }}
        </NTag>
      </div>
      <NDescriptions
        v-if="store.previewDatasetId && store.knownDatasets[store.previewDatasetId]"
        label-placement="top"
        :column="2"
        bordered
        size="small"
        class="mb-4"
      >
        <NDescriptionsItem label="只读业务 seed">
          {{ store.knownDatasets[store.previewDatasetId].seed }}
        </NDescriptionsItem>
        <NDescriptionsItem label="生成器">
          {{ store.knownDatasets[store.previewDatasetId].generator_version }}
        </NDescriptionsItem>
        <NDescriptionsItem label="完整摘要" :span="2">
          {{ store.knownDatasets[store.previewDatasetId].dataset_digest ?? '旧 DRAFT，预览时只读计算' }}
        </NDescriptionsItem>
      </NDescriptions>
    </section>
    <NDivider />
    <section>
      <div class="mb-3 flex flex-wrap items-center gap-3">
        <h2>业务签名</h2>
        <NSelect
          v-model:value="securityFilter"
          clearable
          placeholder="安全分类筛选（不改已选配置）"
          :options="filterOptions"
          style="width: 300px"
        />
        <NButton :loading="store.optionsLoading" @click="store.loadOptions()">刷新能力</NButton>
        <NButton data-testid="pqc-signatures-clear" :disabled="store.submitting" @click="store.selectedSignatures = []">
          清空签名选择
        </NButton>
      </div>
      <div v-for="family in families" :key="family" class="mb-4 rounded border border-solid border-gray-200 p-3">
        <NCheckbox
          :checked="familyLeaves(family).length > 0 && familyCount(family) === familyLeaves(family).length"
          :indeterminate="familyCount(family) > 0 && familyCount(family) < familyLeaves(family).length"
          :disabled="store.submitting"
          @update:checked="checked => toggleFamily(family, checked)"
        >
          {{ family }} · 全选当前可用可见参数
        </NCheckbox>
        <div
          v-for="item in visible.filter(value => value.selection.algorithm_id === family)"
          :key="signatureKey(item.selection)"
          class="my-2 ml-6"
        >
          <NCheckbox
            :data-testid="`pqc-signature-leaf-${item.selection.algorithm_id}-${item.selection.parameter_set_id}-${item.selection.implementation_id}`"
            :checked="selectedKeys.includes(signatureKey(item.selection))"
            :disabled="
              store.submitting || (!item.capability.available && !selectedKeys.includes(signatureKey(item.selection)))
            "
            @update:checked="checked => toggleSignature(item.selection, checked)"
          >
            {{ signatureKey(item.selection) }} · {{ item.security_classification.label }}
          </NCheckbox>
          <p class="text-sm text-gray-500">
            请求实现 {{ item.capability.requested_implementation }} · 实际实现
            {{ item.capability.actual_implementation }} ·
            {{ item.capability.available ? '可用' : item.capability.reason_code }} · 来源
            {{ item.security_classification.source_ref ?? '未登记' }}
          </p>
        </div>
      </div>
      <div class="flex flex-wrap gap-2">
        <span>已选签名（含筛选隐藏项）：</span>
        <NTag
          v-for="sig in store.selectedSignatures"
          :key="signatureKey(sig)"
          closable
          @close="toggleSignature(sig, false)"
        >
          {{ signatureKey(sig)
          }}{{
            !store.options?.signatures.find(item => signatureKey(item.selection) === signatureKey(sig))?.capability
              .available
              ? ' · 已失效'
              : ''
          }}
        </NTag>
      </div>
      <p class="mt-2 text-sm text-gray-500">独立原生 KEM 不作为业务签名。分类表示来源声明，不代表部署获得安全认证。</p>
    </section>
    <NDivider />
    <section>
      <h2 class="mb-3">KEM 与 TLS 密钥建立</h2>
      <NButton
        data-testid="pqc-keys-clear"
        :disabled="store.submitting"
        class="mb-3"
        @click="store.selectedKeyEstablishmentIds = []"
      >
        清空密钥建立选择
      </NButton>
      <div v-for="item in store.options?.key_establishments ?? []" :key="item.key_establishment_id" class="mb-3">
        <NCheckbox
          :data-testid="`pqc-ke-leaf-${item.key_establishment_id}`"
          :checked="store.selectedKeyEstablishmentIds.includes(item.key_establishment_id)"
          :disabled="
            store.submitting ||
            (!item.available && !store.selectedKeyEstablishmentIds.includes(item.key_establishment_id))
          "
          @update:checked="checked => toggleKey(item.key_establishment_id, checked)"
        >
          {{ item.label }} · {{ item.security_classification.label }}
        </NCheckbox>
        <p class="text-sm text-gray-500">
          {{ item.tls_profile_id }} · {{ item.expected_group }} · {{ item.available ? '绑定已验证' : item.reason_code }}
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <NTag v-for="id in store.selectedKeyEstablishmentIds" :key="id" closable @close="toggleKey(id, false)">
          {{ id
          }}{{
            !store.options?.key_establishments.find(item => item.key_establishment_id === id)?.available
              ? ' · 已失效'
              : ''
          }}
        </NTag>
      </div>
      <p class="mt-2 text-sm text-gray-500">
        TLS KEM 来自所选 TLS 构建证据；两条 Profile 的证书认证均为 ECDSA P-256。签名与 KEM 分类分别选择。
      </p>
    </section>
    <NDivider />
    <section>
      <h2 class="mb-3">执行场景与组合预览</h2>
      <NCheckboxGroup v-model:value="store.selectedScenarios" :disabled="store.submitting">
        <NSpace>
          <NCheckbox
            v-for="scene in store.options?.scenarios ?? []"
            :key="scene.id"
            :value="scene.id"
            :disabled="
              !scene.available && !store.selectedScenarios.includes(scene.id as 'normal' | 'first-amount-plus-one')
            "
          >
            {{ scene.id === 'normal' ? '正常' : '固定故障：首笔传输副本金额 +1 分'
            }}{{ scene.reason ? ` · ${scene.reason}` : '' }}
          </NCheckbox>
        </NSpace>
      </NCheckboxGroup>
      <p class="my-3">
        固定：packet_size=100 · threads=1 · concurrency=1 · fresh_per_packet · 超时 10 / 120 / 600 秒（每个 Run）
      </p>
      <NAlert v-if="store.preview" :type="store.preview.can_execute ? 'info' : 'error'" class="mb-3">
        {{ store.preview.case_count }} 个组合 · {{ store.preview.planned_item_executions }} 笔计划处理；每组合执行一次。
        <p v-for="(error, index) in store.preview.invalid_selections" :key="index">
          {{ error.field }} · {{ error.error_code }} · {{ error.message }}
        </p>
      </NAlert>
      <NCollapse v-if="store.preview?.can_execute" class="mb-3">
        <NCollapseItem title="完整组合预览">
          <div v-for="item in store.preview.cases" :key="item.ordinal" class="mb-1">
            {{ item.ordinal }} · {{ item.dataset.display_name }} · {{ signatureKey(item.signature.selection) }} ·
            {{ item.key_establishment.label }} · {{ item.scenario }}
          </div>
        </NCollapseItem>
      </NCollapse>
      <NSpace align="center">
        <NButton
          data-testid="pqc-experiment-preview"
          :disabled="!!store.invalidSelection || store.submitting"
          :loading="store.previewLoading"
          @click="store.makePreview()"
        >
          预览全部组合
        </NButton>
        <NButton
          data-testid="pqc-experiment-start"
          type="primary"
          :disabled="!!store.submitReason || store.submitting"
          :loading="store.submitting"
          @click="submit"
        >
          开始对比实验
        </NButton>
        <NText depth="3">{{ store.submitReason }}</NText>
      </NSpace>
    </section>
    <NModal
      v-model:show="showCreate"
      preset="card"
      title="新增模拟批次"
      style="width: 540px"
      :mask-closable="!store.creating"
      :closable="!store.creating"
    >
      <NCheckboxGroup v-model:value="counts" :disabled="store.creating">
        <NSpace>
          <NCheckbox v-for="count in [1, 100, 1000]" :key="count" :value="count">{{ count }} 笔</NCheckbox>
        </NSpace>
      </NCheckboxGroup>
      <NInput
        v-model:value="namePrefix"
        class="my-4"
        :maxlength="64"
        :disabled="store.creating"
        placeholder="名称前缀（选填）"
      />
      <p class="mb-4">系统自动生成业务 seed，并一次完成内容固化。创建批次不会开始付款实验。</p>
      <NAlert v-if="store.datasetError" type="error" class="mb-3">{{ store.datasetError }}</NAlert>
      <NButton
        data-testid="pqc-dataset-create"
        type="primary"
        :disabled="counts.length === 0 || store.creating"
        :loading="store.creating"
        @click="create"
      >
        创建并加入实验
      </NButton>
    </NModal>
  </NCard>
</template>
