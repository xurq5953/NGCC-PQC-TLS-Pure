<script setup lang="ts">
import { ref, watch } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import * as api from '@/service/pqc/benchmark-api';
const show = defineModel<boolean>('show', { default: false });
const store = usePqcExperimentStore();
watch(show, value => {
  if (value) void store.loadDatasets();
});
const props = defineProps<{ formatPayload?: (value: string) => string }>();
const deleting = ref<string | null>(null);
const detailId = ref<string | null>(null);
const detailPage = ref<Awaited<ReturnType<typeof api.dataset>> | null>(null);
const detailError = ref<string | null>(null);
const detailLoading = ref(false);
let detailRevision = 0;
async function read(id: string, page = 1): Promise<void> {
  const revision = ++detailRevision;
  detailId.value = id;
  detailPage.value = null;
  detailError.value = null;
  detailLoading.value = true;
  try {
    const value = await api.dataset(id, page);
    if (revision === detailRevision) detailPage.value = value;
  } catch (error) {
    if (revision === detailRevision) detailError.value = error instanceof Error ? error.message : '读取失败';
  } finally {
    if (revision === detailRevision) detailLoading.value = false;
  }
}
async function create(): Promise<void> {
  if (await store.createBatches([100], store.datasetName)) {
    store.datasetSource = 'existing';
    show.value = false;
  }
}
async function remove(id: string): Promise<void> {
  deleting.value = id;
  try {
    await store.removeDataset(id);
  } finally {
    deleting.value = null;
  }
}
</script>

<template>
  <NDrawer
    v-model:show="show"
    :width="680"
    :auto-focus="false"
    :mask-closable="!store.starting"
    style="max-width: 100vw"
  >
    <NDrawerContent title="测试数据" :closable="!store.starting">
      <NRadioGroup
        :value="store.datasetSource"
        :disabled="store.starting || store.creating"
        class="mb-4"
        @update:value="
          value => {
            if (value === 'auto') store.selectDataset(null);
            else store.datasetSource = 'existing';
          }
        "
      >
        <NSpace>
          <NRadio value="auto">默认模拟消息</NRadio>
          <NRadio value="existing">已有数据</NRadio>
        </NSpace>
      </NRadioGroup>
      <p v-if="store.datasetSource === 'auto'" class="mb-4">实验开始时生成 100 条测试消息，每条 256 B。</p>
      <h3 class="mb-3 font-medium">已有数据</h3>
      <NInput
        v-model:value="store.datasetQuery"
        placeholder="搜索数据名称"
        class="mb-3"
        @update:value="() => store.loadDatasets(1)"
      />
      <details class="mb-4">
        <summary class="mb-3 cursor-pointer">新建通用测试数据</summary>
        <p class="mb-3 text-gray-500">生成 100 条通用消息，每条 256 B。</p>
        <NInput
          v-model:value="store.datasetName"
          :maxlength="64"
          :disabled="store.starting || store.creating"
          placeholder="数据名称（选填）"
          class="mb-3"
        />
        <NButton :loading="store.creating" :disabled="store.starting || store.creating" class="mb-4" @click="create">
          新建并选用
        </NButton>
      </details>
      <NAlert v-if="store.datasetError" type="error" class="mb-3">{{ store.datasetError }}</NAlert>
      <NSpin :show="store.datasetsLoading">
        <div v-for="item in store.datasets" :key="item.dataset_id" class="mb-4 border-b border-gray-200 pb-3">
          <NRadio
            :checked="store.datasetSource === 'existing' && store.selectedDatasetIds[0] === item.dataset_id"
            :disabled="
              store.starting ||
              store.creating ||
              !!item.workload_profile ||
              item.item_count !== 100 ||
              !!item.deleted_at
            "
            @update:checked="() => store.selectDataset(item.dataset_id)"
          >
            {{ item.display_name }} · {{ item.item_count }}条
          </NRadio>
          <p class="my-1 break-all text-gray-500">
            {{ item.created_at }} · {{ item.dataset_digest?.slice(0, 16) ?? '开始时自动固化' }}
          </p>
          <NSpace>
            <NButton size="small" @click="read(item.dataset_id)">查看</NButton>
            <NPopconfirm :disabled="store.starting || !!deleting" @positive-click="remove(item.dataset_id)">
              <template #trigger>
                <NButton size="small" :disabled="store.starting || !!deleting">删除</NButton>
              </template>
              删除这份测试数据？历史结果保留。
            </NPopconfirm>
          </NSpace>
        </div>
        <NEmpty v-if="!store.datasets.length" description="暂无匹配数据，可使用自动生成" />
      </NSpin>
      <NPagination
        :page="store.datasetPage"
        :page-size="20"
        :item-count="store.datasetTotal"
        :disabled="store.starting"
        @update:page="store.loadDatasets"
      />
      <section v-if="detailId" class="mt-5">
        <h3 class="mb-2 font-medium">数据详情</h3>
        <p class="break-all">
          {{ detailId }} · {{ store.knownDatasets[detailId]?.generator_version }} · seed
          {{ store.knownDatasets[detailId]?.seed }}
        </p>
        <NAlert v-if="detailError" type="error">{{ detailError }}</NAlert>
        <NSpin :show="detailLoading">
          <pre class="mt-2 max-h-80 overflow-auto text-sm">{{
            (detailPage?.items ?? [])
              .map(
                item =>
                  `${item.item_index} · ${item.raw_bytes} B · ${props.formatPayload ? props.formatPayload(item.payload_b64) : item.payload_b64}`
              )
              .join('\n')
          }}</pre>
        </NSpin>
        <NPagination
          v-if="detailPage"
          :page="detailPage.page"
          :page-size="20"
          :item-count="detailPage.total"
          @update:page="page => detailId && read(detailId, page)"
        />
      </section>
    </NDrawerContent>
  </NDrawer>
</template>
