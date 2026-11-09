<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { usePqcExperimentStore } from '@/service/pqc/experiment-store';
import TlsWorkspaceShell from '@/features/benchmark/TlsWorkspaceShell.vue';
import BusinessDatasetDrawer from './BusinessDatasetDrawer.vue';
import BusinessPayloadForm from './BusinessPayloadForm.vue';
import BusinessPayloadPreview from './BusinessPayloadPreview.vue';
import BusinessSummary from './BusinessSummary.vue';
import CommunicationLoadForm from './CommunicationLoadForm.vue';
import SceneSelector from './SceneSelector.vue';
import { useBusinessDraft } from './useBusinessDraft';
import { byteFormat, describeRaw, randomSeed, scenes } from './payload';
import './financial-business.css';

const store = usePqcExperimentStore(),
  router = useRouter(),
  route = useRoute();
const {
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
} = useBusinessDraft();
const datasets = ref<InstanceType<typeof BusinessDatasetDrawer>>();
const toast = ref('');
let timer: ReturnType<typeof setTimeout> | undefined;
function notify(value: string): void {
  toast.value = value;
  clearTimeout(timer);
  timer = setTimeout(() => {
    toast.value = '';
  }, 4000);
}
const total = computed(() => sizes.value.reduce((sum, n) => sum + n, 0));
const size = computed(() => {
  const min = Math.min(...sizes.value),
    max = Math.max(...sizes.value);
  return min === max ? `${min.toLocaleString()} B` : `${min.toLocaleString()}–${max.toLocaleString()} B`;
});
const first = computed(() => describeRaw(raws.value[0] ?? ''));
const displayScene = computed(() =>
  saved.value
    ? first.value.scene === 'legacy' || first.value.scene === 'unknown'
      ? null
      : first.value.scene
    : scene.value
);
const template = computed(() =>
  displayScene.value
    ? (scenes[displayScene.value].templates.find(t => t[0] === first.value.template)?.[1] ?? first.value.template)
    : first.value.template
);
const granularity = computed(() =>
  first.value.granularity && displayScene.value
    ? `${first.value.granularity} ${scenes[displayScene.value].unit} / 条`
    : '按原报文内容'
);
const locked = computed(() => busy.value || store.starting);
async function saveSample(): Promise<void> {
  if (await save()) notify('业务样本已保存到服务器。');
}
async function next(): Promise<void> {
  if (await save()) {
    store.businessConfirmed = true;
    await router.push('/pqc/benchmark');
  }
}
async function choose(id: string): Promise<void> {
  if (await useDataset(id)) {
    datasets.value?.close();
    notify('已选用服务器原报文；通信与 TLS 配置保持当前值。');
  }
}
function removed(id: string): void {
  if (saved.value?.dataset.dataset_id === id) {
    edit();
    notify('已删除当前样本，现为新的业务草稿。');
  }
}
function regenerate(): void {
  if (!locked.value) {
    draft.value.seed = randomSeed();
    notify(`已生成新的 ${raws.value.length.toLocaleString()} 项合成数据。`);
  }
}
let activated = false;
async function activate(): Promise<void> {
  if (activated || route.path !== '/pqc/payment/workbench') return;
  activated = true;
  if (
    route.query.group_id ||
    route.query.view === 'history' ||
    route.query.view === 'legacy' ||
    route.query.experiment_id ||
    route.query.run_id ||
    route.query.dataset_id
  ) {
    await router.replace({ path: '/pqc/dashboard/cockpit', query: route.query });
    return;
  }
  store.initializeBusiness();
  const id = store.selectedDatasetIds[0];
  if (store.datasetSource === 'existing' && id && saved.value?.dataset.dataset_id !== id) await useDataset(id);
  else if (saved.value && (store.datasetSource !== 'existing' || id !== saved.value.dataset.dataset_id)) edit();
}
onMounted(activate);
onActivated(activate);
onDeactivated(() => {
  activated = false;
  datasets.value?.close();
});
onBeforeUnmount(() => clearTimeout(timer));
watch(
  () => route.fullPath,
  () => {
    if (activated) {
      activated = false;
      void activate();
    }
  }
);
</script>

<template>
  <TlsWorkspaceShell page="business">
    <main class="financial-business" data-testid="financial-business-settings">
      <div class="content page">
        <header class="heading page-heading">
          <div>
            <div class="eyebrow">FINANCIAL WORKLOAD CONFIGURATION</div>
            <h1>金融业务设置</h1>
            <p>准备金融业务报文，配置通信负载。密码算法在下一步独立选择。</p>
          </div>
        </header>
        <SceneSelector :scene="saved ? displayScene : scene" :disabled="locked" @select="switchScene" />
        <div v-if="saved" class="saved-banner">
          <div>
            <b>{{ saved.dataset.display_name }}</b>
            <p>
              已保存样本 · 原文只读 · {{ saved.dataset.dataset_id }}
              <br />
              生成参数不从历史样本反推。新建草稿使用该场景保留的表单设置。
            </p>
          </div>
          <div class="button-row">
            <button class="btn" :disabled="locked" @click="datasets?.open()">选择其他样本</button>
            <button class="btn" :disabled="locked" @click="edit">新建编辑草稿</button>
          </div>
        </div>
        <div v-if="error" class="payload-error page-error" role="alert">{{ error }}</div>
        <div v-if="unresolved" class="saved-banner">
          <p>{{ busy ? '正在读取所选样本…' : '所选样本尚未完整读取，请重试或明确新建草稿。' }}</p>
          <div class="button-row">
            <button
              class="btn"
              :disabled="locked"
              @click="store.selectedDatasetIds[0] && useDataset(store.selectedDatasetIds[0])"
            >
              重新读取
            </button>
            <button class="btn" :disabled="locked" @click="edit">新建业务草稿</button>
          </div>
        </div>
        <div v-else class="workspace">
          <div class="work-main">
            <BusinessPayloadForm
              v-if="!saved"
              :scene="scene"
              :draft="draft"
              :disabled="locked"
              :size="size"
              :total="byteFormat(total)"
              :error="payloadError"
              @samples="datasets?.open()"
              @regenerate="regenerate"
            />
            <section v-else class="panel">
              <header class="panel-heading">
                <div class="panel-title">
                  <span class="num">01</span>
                  <h2>
                    业务报文
                    <span class="sub">服务器原文</span>
                  </h2>
                </div>
              </header>
              <div class="panel-body">
                <p>{{ displayScene ? scenes[displayScene].title : '历史 / 通用报文' }} · {{ template }}</p>
                <div class="byte-chips">
                  <span>
                    独立报文
                    <b>{{ raws.length.toLocaleString() }} 项</b>
                  </span>
                  <span>
                    每条
                    <b>{{ size }}</b>
                  </span>
                  <span>
                    本组净载荷
                    <b>{{ byteFormat(total) }}</b>
                  </span>
                </div>
                <p class="payload-hint mono">Digest · {{ saved.dataset.dataset_digest }}</p>
              </div>
            </section>
            <CommunicationLoadForm
              v-if="!saved || saved.dataset.workload_profile_id"
              :scene="scene"
              :disabled="locked"
            />
            <p v-else class="saved-banner">
              旧协议历史数据 · 保留原有 {{ raws.length }} 项，执行方式按原实验记录解释。
            </p>
            <BusinessPayloadPreview
              :raws="raws"
              :sizes="sizes"
              :items="saved?.items"
              :disabled="!!payloadError || locked"
              @notify="notify"
            />
          </div>
          <BusinessSummary
            :scene="displayScene"
            :template="template"
            :granularity="granularity"
            :size="size"
            :network-count="store.selectedNetworkIds.length"
            :rounds="store.repetitions"
            :total="total"
            :disabled="!!invalid || store.starting"
            :busy="busy"
            :saved="!!saved"
            :item-count="raws.length"
            :legacy="!!saved && !saved.dataset.workload_profile_id"
            @next="next"
            @save="saveSample"
          />
        </div>
        <div v-if="invalid && !payloadError" class="payload-error" role="alert">{{ invalid }}</div>
        <footer class="footer">
          <span>NGCC-PQC-TLS · 金融业务应用层</span>
          <span>合成业务 · 本地实验 · 不连接真实资金与风控系统</span>
        </footer>
      </div>
      <BusinessDatasetDrawer
        ref="datasets"
        :busy="locked"
        :error="error"
        :selected-id="saved?.dataset.dataset_id"
        @use="choose"
        @removed="removed"
      />
      <div v-if="toast" class="toast show" role="status">{{ toast }}</div>
    </main>
  </TlsWorkspaceShell>
</template>
