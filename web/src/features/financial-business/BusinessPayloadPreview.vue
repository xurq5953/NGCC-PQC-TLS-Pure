<script setup lang="ts">
import { computed, onDeactivated, ref, watch } from 'vue';
import BusinessIcon from './BusinessIcon.vue';
import { decodeRaw, describeRaw, downloadJson, previewRaw, rawBytes } from './payload';
const props = defineProps<{ raws: string[]; sizes: number[]; items?: string[]; disabled: boolean }>();
const emit = defineEmits<{ notify: [message: string] }>();
const tab = ref('table'),
  page = ref(1),
  detailIndex = ref(0);
const dialog = ref<HTMLDialogElement>();
onDeactivated(() => dialog.value?.close());
watch(
  () => props.raws,
  () => {
    page.value = 1;
    dialog.value?.close();
  }
);
const first = computed(() => describeRaw(props.raws[0] ?? ''));
const headers = computed(() =>
  first.value.scene === 'unknown'
    ? ['报文编号', '原文类型', '业务条目', '内容']
    : first.value.scene === 'risk'
      ? ['报文编号', '调用应用', '查询类型', '特征数量']
      : first.value.scene === 'clearing'
        ? ['报文编号', '发送机构', '明细数', '借方金额合计']
        : ['报文编号', '付款企业', '指令数', '报文内金额合计']
);
const rows = computed(() =>
  props.raws
    .slice((page.value - 1) * 5, page.value * 5)
    .map((raw, i) => ({ ...describeRaw(raw, (page.value - 1) * 5 + i), raw, index: (page.value - 1) * 5 + i }))
);
const detail = computed(() => props.raws[detailIndex.value] ?? '');
const actualSize = (index: number): number => props.sizes[index] ?? rawBytes(props.raws[index] ?? '');
async function copy(): Promise<void> {
  try {
    let value = detail.value,
      binary = false;
    const encoded = props.items?.[detailIndex.value];
    if (encoded) {
      try {
        decodeRaw(encoded);
      } catch {
        value = encoded;
        binary = true;
      }
    }
    await navigator.clipboard.writeText(value);
    emit('notify', binary ? '非 UTF-8 原报文已复制为完整 Base64 编码。' : '完整业务报文已复制。');
  } catch {
    emit('notify', '剪贴板不可用，请通过导出获取完整原文。');
  }
}
function show(index: number): void {
  detailIndex.value = index;
  dialog.value?.showModal();
}
</script>

<template>
  <section class="panel preview-panel">
    <header class="panel-heading">
      <div class="panel-title">
        <span class="num">03</span>
        <h2>报文预览</h2>
      </div>
      <div class="tabs" role="tablist" aria-label="预览方式">
        <button
          id="tab-table"
          class="tab"
          :class="{ active: tab === 'table' }"
          role="tab"
          :aria-selected="tab === 'table'"
          aria-controls="view-table"
          @click="tab = 'table'"
        >
          业务明细
        </button>
        <button
          id="tab-json"
          class="tab"
          :class="{ active: tab === 'json' }"
          role="tab"
          :aria-selected="tab === 'json'"
          aria-controls="view-json"
          @click="tab = 'json'"
        >
          JSON 原文
        </button>
      </div>
      <button
        class="btn btn-quiet"
        :aria-label="`导出当前 ${raws.length} 项业务数据`"
        :disabled="disabled"
        @click="
          downloadJson(`NGCC_${raws.length}_messages.json`, {
            message_count: raws.length,
            encoding: 'utf-8',
            raw_byte_lengths: sizes,
            raw_messages: raws,
            payload_b64: items
          })
        "
      >
        <BusinessIcon name="download" />
      </button>
    </header>
    <div id="view-table" role="tabpanel" aria-labelledby="tab-table" :hidden="tab !== 'table'">
      <div class="table-scroll">
        <table>
          <thead>
            <tr>
              <th v-for="h in headers" :key="h" scope="col">{{ h }}</th>
              <th scope="col">实际大小</th>
              <th scope="col"><span class="sr-only">操作</span></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.index">
              <td class="sample-id mono">{{ row.id }}</td>
              <td>{{ row.origin }}</td>
              <td>{{ row.count }}</td>
              <td class="mono">{{ row.value }}</td>
              <td class="mono">{{ actualSize(row.index).toLocaleString() }} B</td>
              <td><button class="row-btn" @click="show(row.index)">查看原文</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="table-foot">
        <span>
          第 {{ (page - 1) * 5 + 1 }}–{{ Math.min(page * 5, raws.length) }} 条 / 共 {{ raws.length }} 条独立报文
        </span>
        <div class="table-pages">
          <button class="page-btn" aria-label="上一页" :disabled="page === 1" @click="page--">‹</button>
          <span class="mono">{{ page }} / {{ Math.ceil(raws.length / 5) }}</span>
          <button class="page-btn" aria-label="下一页" :disabled="page * 5 >= raws.length" @click="page++">›</button>
        </div>
      </div>
    </div>
    <div id="view-json" role="tabpanel" aria-labelledby="tab-json" :hidden="tab !== 'json'">
      <pre class="json-preview">{{ previewRaw(raws[0] ?? '') }}</pre>
      <div class="code-note">
        展示第 1 条报文；长测试扩展字段仅在预览中折叠，复制和导出保留完整字节。
        <button class="row-btn" @click="show(0)">查看 / 复制</button>
      </div>
    </div>
    <dialog ref="dialog" aria-labelledby="detail-title" @click="e => e.target === dialog && dialog?.close()">
      <header class="dialog-header">
        <div>
          <h2 id="detail-title">业务报文 · {{ describeRaw(detail, detailIndex).id }}</h2>
          <p>UTF-8 实际大小 {{ actualSize(detailIndex) }} B · 长扩展字段仅在预览中折叠</p>
        </div>
        <button class="close" aria-label="关闭原文" @click="dialog?.close()"><BusinessIcon name="x" /></button>
      </header>
      <div class="dialog-body">
        <pre>{{ previewRaw(detail) }}</pre>
      </div>
      <footer class="dialog-actions">
        <button class="btn" @click="copy">
          <BusinessIcon name="copy" />
          复制完整原文
        </button>
        <button class="btn btn-primary" @click="dialog?.close()">关闭</button>
      </footer>
    </dialog>
  </section>
</template>
