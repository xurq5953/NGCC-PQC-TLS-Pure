<script setup lang="ts">
import { ref } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import * as api from '@/service/pqc/benchmark-api';
import BusinessIcon from './BusinessIcon.vue';
const props = defineProps<{ busy: boolean; selectedId?: string; error: string | null }>();
const emit = defineEmits<{ use: [id: string]; removed: [id: string] }>();
const store = usePqcExperimentStore();
const dialog = ref<HTMLDialogElement>(),
  deleteId = ref<string | null>(null),
  deleting = ref(false);
async function open(): Promise<void> {
  dialog.value?.showModal();
  deleteId.value = null;
  await store.loadDatasets(1);
}
function close(): void {
  dialog.value?.close();
}
async function remove(): Promise<void> {
  if (!deleteId.value || deleting.value || props.busy || store.starting) return;
  deleting.value = true;
  store.datasetError = null;
  const id = deleteId.value;
  try {
    const value = await api.removeDataset(id);
    if (store.knownDatasets[id]) store.knownDatasets[id].deleted_at = value.deleted_at;
    emit('removed', id);
    deleteId.value = null;
    await store.loadDatasets();
  } catch (cause) {
    store.datasetError = cause instanceof Error ? cause.message : '删除失败';
  } finally {
    deleting.value = false;
  }
}
defineExpose({ open, close });
</script>

<template>
  <dialog ref="dialog" aria-labelledby="samples-title" @cancel="e => (busy || deleting) && e.preventDefault()">
    <header class="dialog-header">
      <div>
        <h2 id="samples-title">已保存的业务样本</h2>
        <p>使用服务器原报文；网络、轮次和 TLS 配置保持当前值。</p>
      </div>
      <button class="close" :disabled="busy || deleting" aria-label="关闭样本列表" @click="close">
        <BusinessIcon name="x" />
      </button>
    </header>
    <div class="dialog-body">
      <p v-if="error" class="payload-error" role="alert">{{ error }}</p>
      <p v-if="busy" role="status">正在读取完整报文…</p>
      <label class="sr-only" for="dataset-search">搜索样本名称</label>
      <form class="button-row dataset-search" @submit.prevent="store.loadDatasets(1)">
        <input id="dataset-search" v-model="store.datasetQuery" placeholder="搜索样本名称" />
        <button class="btn" :disabled="store.datasetsLoading || busy">搜索</button>
      </form>
      <p v-if="store.datasetsLoading" role="status">正在读取样本…</p>
      <p v-if="store.datasetError" class="payload-error" role="alert">{{ store.datasetError }}</p>
      <div v-for="item in store.datasets" :key="item.dataset_id" class="local-row">
        <div>
          <h3>
            {{ item.display_name }}
            <span v-if="selectedId === item.dataset_id" class="inline-badge">当前使用</span>
          </h3>
          <p>{{ item.item_count }} 条 · {{ new Date(item.created_at).toLocaleString('zh-CN', { hour12: false }) }}</p>
          <p v-if="!item.workload_profile_id">旧协议历史数据 · 仅供查看/旧实验</p>
          <p class="mono">{{ item.dataset_digest?.slice(0, 20) }} · {{ item.raw_bytes.toLocaleString() }} B</p>
        </div>
        <div class="button-row">
          <button
            class="btn btn-primary"
            :disabled="busy || deleting || store.starting || !!item.deleted_at"
            @click="emit('use', item.dataset_id)"
          >
            查看 / 使用
          </button>
          <button
            class="btn btn-quiet"
            :disabled="busy || deleting || store.starting"
            @click="deleteId = item.dataset_id"
          >
            删除
          </button>
        </div>
      </div>
      <div v-if="!store.datasetsLoading && !store.datasets.length" class="empty-state">
        <BusinessIcon name="folder" />
        <b>还没有匹配的业务样本</b>
        <p>保存当前业务样本后，可在这里复用。</p>
      </div>
      <div v-if="deleteId" class="payload-error" role="alert">
        删除“{{ store.knownDatasets[deleteId]?.display_name }}”？历史结果保留。
        <div class="button-row">
          <button class="btn" :disabled="deleting" @click="deleteId = null">取消</button>
          <button class="btn" :disabled="deleting" @click="remove">{{ deleting ? '正在删除…' : '确认删除' }}</button>
        </div>
      </div>
      <div class="table-foot">
        <span>共 {{ store.datasetTotal }} 份样本</span>
        <div class="table-pages">
          <button
            class="btn"
            :disabled="busy || store.datasetsLoading || store.datasetPage <= 1"
            @click="store.loadDatasets(store.datasetPage - 1)"
          >
            上一页
          </button>
          <span>{{ store.datasetPage }}</span>
          <button
            class="btn"
            :disabled="busy || store.datasetsLoading || store.datasetPage * 20 >= store.datasetTotal"
            @click="store.loadDatasets(store.datasetPage + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </div>
    <footer class="dialog-actions">
      <button class="btn" :disabled="busy || deleting" @click="close">关闭</button>
    </footer>
  </dialog>
</template>
