/** Shared authenticated control request; independent of the optional legacy APIs. */
import type { CustomAxiosRequestConfig } from '@sa/axios';
import { ContractBoundaryError, normalizeControl } from '@/service/pqc/generated/boundary';
import { request } from '@/service/request';
export interface PqcRequestOptions {
  signal?: AbortSignal;
}

export class PqcControlError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly http_status?: number
  ) {
    super(`${code} · ${message}`);
    this.name = 'PqcControlError';
  }
}

function cancelDeferredToast(error: unknown): void {
  const maybeError = error as { cancelErrorMsg?: () => void } | null | undefined;
  maybeError?.cancelErrorMsg?.();
}

/**
 * Normalize the raw HTTP response exactly once.
 * `flat.data` is already unwrapped by the shared request transform and is
 * camelCase; only `flat.response.status` + `flat.response.data` are canonical.
 */
async function executeControl<T>(config: CustomAxiosRequestConfig, options: PqcRequestOptions = {}): Promise<T> {
  const flat = await request<unknown>({ ...config, ...(options.signal ? { signal: options.signal } : {}) });
  const rawResponse = flat.response;

  if (flat.error) cancelDeferredToast(flat.error);
  if (!rawResponse) {
    throw flat.error ?? new Error('PQC control request returned no HTTP response');
  }

  try {
    return normalizeControl(rawResponse.status, rawResponse.data) as T;
  } catch (error) {
    // Preserve the public business rejection reason after the canonical
    // boundary rejected the response; never turn a rejection into a DTO.
    const envelope = rawResponse.data as {
      code?: unknown;
      msg?: unknown;
      data?: { errorCode?: unknown; error_code?: unknown };
    } | null;
    const exactFailure =
      envelope !== null &&
      typeof envelope === 'object' &&
      Object.keys(envelope).length === 3 &&
      'code' in envelope &&
      'msg' in envelope &&
      'data' in envelope &&
      typeof envelope.code === 'string' &&
      /^\d{4}$/.test(envelope.code) &&
      envelope.code !== '0000' &&
      typeof envelope.msg === 'string';
    if (exactFailure && envelope.code === '4400') {
      const code = envelope.data?.errorCode ?? envelope.data?.error_code;
      if (typeof code === 'string') throw new PqcControlError(code, envelope.msg as string, rawResponse.status);
    }
    if (exactFailure) throw new PqcControlError(envelope.code as string, envelope.msg as string, rawResponse.status);
    if (error instanceof ContractBoundaryError && error.code === 'CONTROL_API_ERROR') {
      throw new ContractBoundaryError(error.code, `${error.message} (HTTP ${rawResponse.status})`, rawResponse.status);
    }
    throw error;
  }
}

const pendingReads = new Map<string, Promise<unknown>>();

export async function control<T>(config: CustomAxiosRequestConfig, options: PqcRequestOptions = {}): Promise<T> {
  if (String(config.method ?? 'get').toLowerCase() !== 'get') return executeControl<T>(config, options);
  const key = String(config.url);
  const previous = pendingReads.get(key);
  const current = (async () => {
    if (previous) await previous.catch(() => {});
    if (options.signal?.aborted) throw new DOMException('PQC read scope closed', 'AbortError');
    return executeControl<T>(config, options);
  })();
  pendingReads.set(key, current);
  try {
    return await current;
  } finally {
    if (pendingReads.get(key) === current) pendingReads.delete(key);
  }
}
