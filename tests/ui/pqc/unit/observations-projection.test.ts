import { createHash, webcrypto } from 'node:crypto';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ArtifactContent, ArtifactManifestEntry } from '@/service/pqc/types';
import type { ObservationBinding } from '@/service/pqc/observations';

import { observationDetails } from '@/service/pqc/observations';

const RUN_ID = '11111111-1111-4111-8111-111111111111';
const OTHER_RUN_ID = '11111111-1111-4111-8111-111111111112';
const PACKET_ID = '33333333-3333-4333-8333-333333333331';
const OTHER_PACKET_ID = '33333333-3333-4333-8333-333333333332';
const REQUEST_ID = '44444444-4444-4444-8444-444444444441';
const OTHER_REQUEST_ID = '44444444-4444-4444-8444-444444444442';
const CERT_DIGEST = 'a'.repeat(64);

const binding: ObservationBinding = { run_id: RUN_ID, packet_id: PACKET_ID, request_id: REQUEST_ID };

beforeEach(() => vi.stubGlobal('crypto', webcrypto));
afterEach(() => vi.unstubAllGlobals());

function observation(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    run_id: RUN_ID,
    packet_id: PACKET_ID,
    request_id: REQUEST_ID,
    actual_implementation: 'ref',
    reason_codes: {
      actual_implementation: null,
      gateway_context: null,
      certificate_public_key_type: null,
      certificate_verify_algorithm: null
    },
    gateway_context: {
      request_id: REQUEST_ID,
      nginx_request_id: 'c'.repeat(32),
      actual_group: 'X25519MLKEM768',
      cipher: 'TLS_AES_128_GCM_SHA256',
      tls_version: 'TLSv1.3',
      connection_requests: 1,
      early_data: false,
      session_reused: false,
      connection_id: 'connection-1',
      gateway_auth_ref: 'gateway-auth-v1',
      tls_profile_id: 'tls-hybrid-v1'
    },
    transport: {
      tls: {
        certificate_public_facts: {
          server_name: 'localhost',
          public_key_type: 'ECDSA P-256',
          issuer_signature_algorithm: 'ecdsa-with-SHA256',
          handshake_certificate_verify_algorithm: 'ecdsa_secp256r1_sha256',
          handshake_certificate_verify_reason: null,
          server_certificate_der_sha256: CERT_DIGEST,
          ca_certificate_der_sha256: CERT_DIGEST,
          same_chain_for_both_profiles: true
        }
      }
    },
    evidence_refs: [{ kind: 'gateway-log', controlled_ref: 'evidence.gateway-1', sha256: CERT_DIGEST }],
    ...overrides
  };
}

function artifactBytes(bytes: Buffer): { manifest: ArtifactManifestEntry; content: ArtifactContent } {
  const sha256 = createHash('sha256').update(bytes).digest('hex');
  return {
    manifest: { artifact_id: 'observations', name: 'observations.json', size_bytes: bytes.length, sha256 },
    content: {
      run_id: RUN_ID,
      artifact_id: 'observations',
      name: 'observations.json',
      encoding: 'base64',
      content_b64: bytes.toString('base64'),
      size_bytes: bytes.length,
      sha256
    }
  };
}

function artifact(rows: unknown[] = [observation()]): { manifest: ArtifactManifestEntry; content: ArtifactContent } {
  return artifactBytes(Buffer.from(JSON.stringify(rows), 'utf8'));
}

describe('observation artifact projection', () => {
  it('projects same-request evidence while keeping the TLS group distinct from certificate authentication facts', async () => {
    const { manifest, content } = artifact();
    const projected = await observationDetails(RUN_ID, manifest, content, binding);

    expect(projected).toMatchObject({
      run_id: RUN_ID,
      packet_id: PACKET_ID,
      request_id: REQUEST_ID,
      actual_implementation: 'ref',
      gateway_context: { actual_group: 'X25519MLKEM768', request_id: REQUEST_ID },
      certificate_public_facts: {
        public_key_type: 'ECDSA P-256',
        handshake_certificate_verify_algorithm: 'ecdsa_secp256r1_sha256'
      },
      evidence_refs: [{ controlled_ref: 'evidence.gateway-1', sha256: CERT_DIGEST }]
    });
  });

  it('rejects a different Run and returns no projection for a different packet or request', async () => {
    const { manifest, content } = artifact();
    await expect(observationDetails(RUN_ID, manifest, content, { ...binding, run_id: OTHER_RUN_ID })).rejects.toThrow();
    await expect(observationDetails(RUN_ID, manifest, content, { ...binding, packet_id: OTHER_PACKET_ID })).resolves.toBeNull();
    await expect(observationDetails(RUN_ID, manifest, content, { ...binding, request_id: OTHER_REQUEST_ID })).resolves.toBeNull();
  });

  it('does not project a row belonging only to another Run', async () => {
    const { manifest, content } = artifact([observation({ run_id: OTHER_RUN_ID })]);
    await expect(observationDetails(RUN_ID, manifest, content, binding)).resolves.toBeNull();
  });

  it('rejects mismatched artifact identity, envelope hash, or declared byte size', async () => {
    const fixture = artifact();
    await expect(observationDetails(RUN_ID, fixture.manifest, { ...fixture.content, run_id: OTHER_RUN_ID }, binding)).rejects.toThrow();
    await expect(observationDetails(RUN_ID, fixture.manifest, { ...fixture.content, name: 'config.json' }, binding)).rejects.toThrow();
    await expect(observationDetails(RUN_ID, fixture.manifest, { ...fixture.content, sha256: 'd'.repeat(64) }, binding)).rejects.toThrow();
    await expect(observationDetails(RUN_ID, fixture.manifest, { ...fixture.content, size_bytes: fixture.content.size_bytes + 1 }, binding)).rejects.toThrow();
  });

  it('rejects invalid base64, byte hashes, malformed JSON, and certificate/gateway mismatches', async () => {
    const fixture = artifact();
    await expect(observationDetails(RUN_ID, fixture.manifest, { ...fixture.content, content_b64: '!' }, binding)).rejects.toThrow();

    const wrongBytes = Buffer.from(JSON.stringify([observation({ actual_implementation: 'bad' })]), 'utf8');
    await expect(observationDetails(RUN_ID, fixture.manifest, {
      ...fixture.content,
      content_b64: wrongBytes.toString('base64'),
      size_bytes: wrongBytes.length
    }, binding)).rejects.toThrow();

    const malformed = artifactBytes(Buffer.from('{not-json', 'utf8'));
    await expect(observationDetails(RUN_ID, malformed.manifest, malformed.content, binding)).rejects.toThrow();

    const badCertificate = artifact([observation({
      transport: { tls: { certificate_public_facts: { server_certificate_der_sha256: 'not-a-sha256' } } }
    })]);
    await expect(observationDetails(RUN_ID, badCertificate.manifest, badCertificate.content, binding)).rejects.toThrow();

    const validGateway = observation().gateway_context as Record<string, unknown>;
    const badGateway = artifact([observation({ gateway_context: { ...validGateway, request_id: OTHER_REQUEST_ID } })]);
    await expect(observationDetails(RUN_ID, badGateway.manifest, badGateway.content, binding)).rejects.toThrow();
  });

  it('rejects duplicate matching rows instead of choosing one arbitrarily', async () => {
    const row = observation();
    const { manifest, content } = artifact([row, row]);
    await expect(observationDetails(RUN_ID, manifest, content, binding)).rejects.toThrow('重复');
  });
});
