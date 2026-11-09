<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import TlsIcon from './TlsIcon.vue';
import type { Choice } from '@/service/pqc/benchmark-api';
const show = defineModel<boolean>('show', { required: true });
const emit = defineEmits<{ closed: [] }>();
const dialog = ref<HTMLDialogElement | null>(null);
function syncDialog(): void {
  if (show.value && !dialog.value?.open) dialog.value?.showModal();
  else if (!show.value && dialog.value?.open) dialog.value.close();
}
watch(show, syncDialog, { flush: 'post' });
onMounted(syncDialog);
function backdrop(event: MouseEvent): void {
  const element = dialog.value;
  if (!element || event.target !== element) return;
  const box = element.getBoundingClientRect();
  if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom)
    show.value = false;
}
const store = usePqcExperimentStore();
const page = ref(1);
const size = 12;
const pages = computed(() => Math.max(1, Math.ceil(store.caseCount / size)));
watch([show, () => store.caseCount], () => {
  page.value = 1;
});
function choice(id: string, choices: Choice[]): { label: string; reason: string | null } {
  const item = choices.find(row => row.id === id);
  return { label: item?.label ?? id, reason: item?.available ? null : item?.reason || '目录项已失效' };
}
// Build only the visible page; an oversized restored draft need not allocate its full Cartesian product.
const rows = computed(() => {
  const start = (page.value - 1) * size;
  const networks = store.selectedNetworkIds;
  const signatures = store.selectedAuthenticationIds;
  return Array.from({ length: Math.max(0, Math.min(size, store.caseCount - start)) }, (_, offset) => {
    const index = start + offset;
    const network = networks[index % networks.length]!;
    const auth = signatures[Math.floor(index / networks.length) % signatures.length]!;
    const kem = store.selectedKeyEstablishmentIds[Math.floor(index / (networks.length * signatures.length))]!;
    return {
      index: index + 1,
      auth: choice(auth, store.signatureChoices),
      kem: choice(kem, store.kemChoices),
      network: choice(network, store.networkChoices)
    };
  });
});
</script>

<template>
  <dialog
    ref="dialog"
    class="n-drawer-content"
    aria-labelledby="combinations-title"
    @cancel.prevent="show = false"
    @close="
      show = false;
      emit('closed');
    "
    @click="backdrop"
  >
    <div class="dialog-head">
      <div>
        <h2 id="combinations-title">全部候选组合</h2>
        <p>
          {{ store.caseCount }} 个候选组合 · 每组合 {{ store.repetitions }} 次 · 共
          {{ store.caseCount * store.repetitions }} 次完整周期采样
        </p>
      </div>
      <button class="icon-button" type="button" aria-label="关闭组合预览" @click="show = false">
        <TlsIcon name="close" />
      </button>
    </div>
    <div class="dialog-body">
      <div class="dialog-callout" :class="{ warning: !!store.submitReason }">
        {{
          store.submitReason
            ? `当前配置不能开始：${store.submitReason}。下面为待修正的候选组合。`
            : `按签名参数 × KEM 参数 × 网络条件展开；所有组合共用同一份 ${store.workload?.item_count ?? 100} 项业务数据。实际运行结果由后端返回。`
        }}
      </div>
      <div class="table-wrap">
        <table class="tls-combination-table">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">TLS 签名</th>
              <th scope="col">KEM / 密钥建立</th>
              <th scope="col">网络条件</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.index">
              <td>{{ row.index }}</td>
              <td v-for="(cell, index) in [row.auth, row.kem, row.network]" :key="index">
                {{ cell.label }}
                <div v-if="cell.reason" class="table-status">{{ cell.reason }}</div>
              </td>
            </tr>
            <tr v-if="!rows.length">
              <td colspan="4" class="table-empty">选择至少一个签名参数、一个 KEM 参数和一个网络后，可在此查看组合。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="dialog-footer">
      <span>共 {{ store.caseCount }} 组</span>
      <div class="pagination">
        <button class="btn btn-small" type="button" :disabled="page <= 1" @click="page--">上一页</button>
        <span>{{ page }} / {{ pages }}</span>
        <button class="btn btn-small" type="button" :disabled="page >= pages" @click="page++">下一页</button>
      </div>
    </div>
  </dialog>
</template>
