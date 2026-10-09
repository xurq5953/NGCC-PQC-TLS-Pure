<script setup lang="ts">
import { computed } from 'vue';
import type { RunView } from '@/service/pqc/types';

defineOptions({ name: 'PqcProcessingChain' });

interface Props {
  runView: RunView | null;
}

const props = defineProps<Props>();

const details = computed(() => {
  const view = props.runView;
  const candidate = view?.details;
  if (!view || !candidate || !view.detailsPacketId) return null;
  if (candidate.run_id !== view.summary.run_id || candidate.packet_id !== view.detailsPacketId) return null;
  const matchesAttempt = view.result?.attempts.some(
    value =>
      value.run_id === view.summary.run_id &&
      value.packet_id === view.detailsPacketId &&
      value.request_id === candidate.request_id
  );
  if (!matchesAttempt) return null;
  return candidate;
});

const gateway = computed(() => {
  const observation = details.value;
  const context = observation?.gateway_context;
  return context?.request_id === observation?.request_id ? context : null;
});
const certificate = computed(() => details.value?.certificate_public_facts ?? null);
const observationBinding = computed(() => {
  const view = props.runView;
  const packetId = view?.detailsPacketId;
  if (!view || !packetId) return null;
  const attempt = view.result?.attempts.find(
    value => value.run_id === view.summary.run_id && value.packet_id === packetId
  );
  return { runId: view.summary.run_id, packetId, requestId: details.value?.request_id ?? attempt?.request_id ?? null };
});
</script>

<template>
  <NCard data-testid="pqc-processing-chain" :bordered="false" size="small" class="card-wrapper chain-card">
    <div class="section-heading">
      <div>
        <h2>真实处理链</h2>
        <p>付款签名与 TLS 通道分别展示</p>
      </div>
      <NTag v-if="runView" size="small" :bordered="false">
        {{ runView.displayMode === 'history' ? '历史查看' : '实时视图' }}
      </NTag>
    </div>

    <section class="chain-lane signing-lane">
      <div class="lane-label">
        <span class="lane-icon signing-icon">S</span>
        <strong>付款签名</strong>
      </div>
      <div class="chain-nodes">
        <span class="chain-node">C Batch Runner</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">签名付款指令</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">签名付款包</span>
      </div>
      <div class="lane-note">付款签名产生指令认证数据；它不代表 TLS 密钥建立。</div>
    </section>

    <section class="chain-lane transport-lane">
      <div class="lane-label">
        <span class="lane-icon tls-icon">T</span>
        <strong>TLS 1.3 传输</strong>
      </div>
      <div class="chain-nodes transport-nodes">
        <span class="chain-node">C Batch Runner</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">OQS curl</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">OQS Nginx</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">后台银行路由</span>
        <span class="chain-arrow" aria-hidden="true">→</span>
        <span class="chain-node">受理结果</span>
      </div>
      <div class="lane-note">fresh_per_packet · TLS 负责传输保护，不替代付款签名验签。</div>
    </section>

    <section class="details-section">
      <div class="details-title">请求配置与当前付款包观测</div>
      <div data-testid="pqc-observation-binding" class="observation-binding">
        <span>观测范围：单个付款包</span>
        <strong v-if="observationBinding">
          Run {{ observationBinding.runId }} · packet {{ observationBinding.packetId }} · request
          {{ observationBinding.requestId ?? '尚未匹配' }}
        </strong>
        <strong v-else>尚无匹配到当前 Run 的付款包观测</strong>
        <small v-if="!details">
          仅展示 run_id、packet_id 与 request_id 同时匹配的观测；详情未载入或未能同时匹配这三个标识。
        </small>
      </div>
      <div class="details-grid">
        <div class="detail-item">
          <span>请求算法 / 参数集</span>
          <strong v-if="runView">
            {{ runView.summary.config.algorithm.algorithm_id }} /
            {{ runView.summary.config.algorithm.parameter_set_id }}
          </strong>
          <strong v-else>未采集</strong>
        </div>
        <div class="detail-item">
          <span>请求实现 ID</span>
          <strong v-if="runView">{{ runView.summary.config.algorithm.implementation_id }}</strong>
          <strong v-else>未采集</strong>
        </div>
        <div class="detail-item">
          <span>实际实现</span>
          <strong>{{ details?.actual_implementation ?? '未采集' }}</strong>
          <small v-if="!details?.actual_implementation">
            {{ details?.actual_implementation_reason_code ?? '原因未提供' }}
          </small>
        </div>
        <div class="detail-item">
          <span>TLS Profile（请求）</span>
          <strong v-if="runView">{{ runView.summary.config.tls_profile_id }}</strong>
          <strong v-else>未采集</strong>
        </div>
        <div class="detail-item">
          <span>TLS Profile（网关观测）</span>
          <strong>{{ gateway?.tls_profile_id ?? '未采集' }}</strong>
          <small v-if="!gateway">
            {{ details?.gateway_context_reason_code ?? '尚无关联此 Run 与 packet 的网关观测' }}
          </small>
        </div>
        <div data-testid="pqc-actual-tls-group" class="detail-item">
          <span>TLS 实际协商组</span>
          <strong>{{ gateway?.actual_group ?? '未采集' }}</strong>
          <small v-if="!gateway">
            {{ details?.gateway_context_reason_code ?? '尚无关联此 Run 与 packet 的网关观测' }}
          </small>
        </div>
        <div class="detail-item">
          <span>实际 TLS 版本 / 密码套件</span>
          <strong v-if="gateway">{{ gateway.tls_version }} / {{ gateway.cipher }}</strong>
          <strong v-else>未采集</strong>
        </div>
        <div class="detail-item">
          <span>Profile 预期协商组</span>
          <strong v-if="runView">{{ runView.summary.config.tls_profile.expected_group }}</strong>
          <strong v-else>未采集</strong>
          <small>配置预期不作为实际协商证据。</small>
        </div>
      </div>

      <div data-testid="pqc-certificate-evidence" class="certificate-section">
        <div class="details-title">证书公开事实</div>
        <div class="details-grid">
          <div class="detail-item">
            <span>服务器名称</span>
            <strong>{{ certificate?.server_name ?? '未采集' }}</strong>
          </div>
          <div class="detail-item">
            <span>证书公钥类型</span>
            <strong>{{ certificate?.public_key_type ?? '未采集' }}</strong>
            <small v-if="!certificate?.public_key_type">
              {{ details?.certificate_public_key_type_reason_code ?? '原因未提供' }}
            </small>
          </div>
          <div class="detail-item">
            <span>证书签发签名算法</span>
            <strong>{{ certificate?.issuer_signature_algorithm ?? '未采集' }}</strong>
          </div>
          <div class="detail-item">
            <span>握手 CertificateVerify 算法</span>
            <strong>{{ certificate?.handshake_certificate_verify_algorithm ?? '未采集' }}</strong>
            <small v-if="!certificate?.handshake_certificate_verify_algorithm">
              {{
                certificate?.handshake_certificate_verify_reason ??
                details?.certificate_verify_algorithm_reason_code ??
                '原因未提供'
              }}
            </small>
          </div>
          <div class="detail-item hash-item">
            <span>服务器证书 DER SHA-256</span>
            <strong>{{ certificate?.server_certificate_der_sha256 ?? '未采集' }}</strong>
          </div>
          <div class="detail-item hash-item">
            <span>CA 证书 DER SHA-256</span>
            <strong>{{ certificate?.ca_certificate_der_sha256 ?? '未采集' }}</strong>
          </div>
          <div class="detail-item">
            <span>两种 Profile 使用同一证书链</span>
            <strong v-if="certificate?.same_chain_for_both_profiles !== undefined">
              {{ certificate.same_chain_for_both_profiles ? '是' : '否' }}
            </strong>
            <strong v-else>未采集</strong>
          </div>
        </div>
        <div v-if="details" data-testid="pqc-observation-evidence-refs" class="evidence-list">
          <span class="evidence-heading">关联此 Run / packet 的证据引用</span>
          <div
            v-for="reference in details.evidence_refs"
            :key="`${reference.kind}:${reference.controlled_ref}:${reference.sha256}`"
            class="evidence-row"
          >
            <span>{{ reference.kind }} · {{ reference.controlled_ref }}</span>
            <code>{{ reference.sha256 }}</code>
          </div>
          <small v-if="details.evidence_refs.length === 0">该观测未提供受控证据引用。</small>
        </div>
        <div v-else data-testid="pqc-observation-evidence-unmatched" class="evidence-list">
          <span class="evidence-heading">证据引用尚未匹配</span>
          <small>详情仅在 Run ID 与当前 packet ID 同时匹配时显示。</small>
        </div>
      </div>

      <div v-if="runView" class="tls-request-note">
        显示中的 Run：{{ runView.summary.run_id }} · UI 模式：{{ runView.displayMode }} · 保存结果 mode：{{
          runView.result?.mode ?? '尚无已提交结果'
        }}。
      </div>
    </section>
  </NCard>
</template>

<style scoped>
.chain-card {
  min-width: 0;
}
.section-heading,
.lane-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
h2,
p {
  margin: 0;
}
h2,
.details-title {
  font-size: 14px;
  font-weight: 650;
}
.section-heading p,
.lane-note,
.detail-item span,
.detail-item small,
.tls-request-note,
.evidence-heading,
.evidence-list small {
  color: var(--text-color-3);
  font-size: 10px;
}
.section-heading p {
  margin-top: 2px;
}
.chain-lane {
  padding: 10px 0;
  border-top: 1px solid var(--divider-color);
}
.lane-label {
  justify-content: flex-start;
  font-size: 11px;
}
.lane-icon {
  display: grid;
  width: 21px;
  height: 21px;
  place-items: center;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 700;
}
.signing-icon {
  color: #7c3aed;
  background: rgb(124 58 237 / 12%);
}
.tls-icon {
  color: #0284c7;
  background: rgb(2 132 199 / 12%);
}
.chain-nodes {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-top: 7px;
}
.chain-node {
  padding: 4px 7px;
  border: 1px solid var(--divider-color);
  border-radius: 5px;
  background: var(--card-color);
  font-size: 10px;
  line-height: 1.2;
}
.chain-arrow {
  color: var(--text-color-3);
  font-size: 11px;
}
.lane-note {
  margin-top: 5px;
}
.details-section {
  padding-top: 9px;
  border-top: 1px solid var(--divider-color);
}
.details-title {
  margin-bottom: 7px;
  font-size: 12px;
}
.observation-binding {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-bottom: 8px;
  padding: 6px 8px;
  border: 1px solid var(--divider-color);
  border-radius: 5px;
  font-size: 9px;
  overflow-wrap: anywhere;
}
.observation-binding span,
.observation-binding small {
  color: var(--text-color-3);
}
.details-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 7px 12px;
}
.detail-item {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}
.detail-item strong {
  overflow-wrap: anywhere;
  font-size: 10px;
  font-weight: 600;
}
.detail-item small {
  overflow-wrap: anywhere;
  font-size: 9px;
}
.certificate-section {
  margin-top: 10px;
  padding-top: 9px;
  border-top: 1px dashed var(--divider-color);
}
.hash-item {
  grid-column: 1 / -1;
}
.evidence-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 9px;
}
.evidence-heading {
  font-weight: 600;
}
.evidence-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 2px;
  padding: 5px 7px;
  border: 1px solid var(--divider-color);
  border-radius: 5px;
  font-size: 9px;
  overflow-wrap: anywhere;
}
.evidence-row code {
  color: var(--text-color-3);
  overflow-wrap: anywhere;
}
.tls-request-note {
  margin-top: 7px;
  padding-top: 6px;
  border-top: 1px dashed var(--divider-color);
  overflow-wrap: anywhere;
}
</style>
