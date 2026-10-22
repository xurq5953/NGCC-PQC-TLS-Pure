// Generated from contracts/v1/schema.json and errors.json.
// schema sha256: 0ee8e08ee15570b146a18245d3e2ff948b13f828ce49b001d1385ea04d737f2e
// errors sha256: 75d6233807a23af331579d0f8c162957810d1ed0732555d3328e9294c001333e
// Regenerate with tools/contracts/generate_types.py.
const BANK_ERROR_STATUS: Readonly<Record<string, number>> = {"CANCELLED":200,"CONTENT_CONFLICT":409,"CONTROL_API_ERROR":400,"CPU_INCOMPATIBLE":409,"DATASET_CONFLICT":409,"DATASET_DELETED":409,"DATASET_IN_USE":409,"DATASET_NOT_FROZEN":409,"DB_UNAVAILABLE":503,"DUPLICATE_JSON_KEY":422,"EMPTY_SELECTION":409,"EXPERIMENT_LIMIT_EXCEEDED":409,"EXPERIMENT_NOT_FOUND":409,"HTTP_ERROR":502,"IDEMPOTENCY_CONFLICT":409,"IMPLEMENTATION_UNAVAILABLE":409,"IMPLEMENTATION_UNVERIFIED":409,"INTERNAL_ERROR":500,"INVALID_AMOUNT":422,"INVALID_BASE64":422,"INVALID_ENCODING":422,"INVALID_EXPERIMENT_SELECTION":409,"INVALID_ID":422,"INVALID_JSON":422,"INVALID_PURPOSE":422,"INVALID_STATE_TRANSITION":409,"KEY_REF_INVALID":422,"LIMIT_EXCEEDED":413,"NATIVE_FAILURE":500,"NATIVE_INPUT_INVALID":422,"NATIVE_TIMEOUT":504,"NATIVE_UNAVAILABLE":409,"NOT_BUILT":409,"NOT_DECLARED":409,"NOT_MEASURED":200,"PACKET_SYNTAX_INVALID":422,"PREVIEW_STALE":409,"PROFILE_MISMATCH":409,"PROFILE_UNVERIFIED":409,"RECOVERY_REQUIRED":409,"RESULT_INCOMPLETE":502,"RUN_ALREADY_ACTIVE":409,"RUN_CONTEXT_MISMATCH":409,"RUN_NOT_FOUND":409,"SCHEMA_INVALID":422,"SELFTEST_FAILED":409,"SIGNATURE_INVALID":200,"SOURCE_UNVERIFIED":409,"TLS_CERTIFICATE_ERROR":502,"TLS_HANDSHAKE_FAILED":502,"TLS_TRANSPORT_ERROR":502,"TRAILING_BYTES":422,"UNAUTHORIZED":403,"UNKNOWN_FIELD":422,"UNKNOWN_IMPLEMENTATION":422};

export class ContractBoundaryError extends Error {
  readonly code: string;
  readonly http_status?: number;

  constructor(code: string, message: string, httpStatus?: number) {
    super(message);
    this.name = 'ContractBoundaryError';
    this.code = code;
    this.http_status = httpStatus;
  }
}

function fail(code: string, message: string): never {
  throw new ContractBoundaryError(code, message);
}

function toSnakeCase(key: string): string {
  return key.replace(/(?<=[a-z])[A-Z]|(?<!^)[A-Z](?=[a-z])/g, '_$&').toLowerCase();
}

function normalizeKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(normalizeKeys);
  if (value !== null && typeof value === 'object') {
    const output: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value)) {
      if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(key)) {
        fail('SCHEMA_INVALID', 'response object has an invalid member name');
      }
      const canonical = toSnakeCase(key);
      if (!/^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/.test(canonical)) {
        fail('SCHEMA_INVALID', 'response object has a noncanonical member name');
      }
      if (Object.prototype.hasOwnProperty.call(output, canonical)) {
        fail('SCHEMA_INVALID', 'response aliases collide after snake_case normalization');
      }
      output[canonical] = normalizeKeys(item);
    }
    return output;
  }
  return value;
}

function isObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}

export function normalizeControl(httpStatus: number, body: unknown): unknown {
  if (typeof httpStatus !== 'number' || !Number.isInteger(httpStatus) || httpStatus < 200 || httpStatus >= 300) {
    fail('CONTROL_API_ERROR', 'control API request failed');
  }
  if (!isObject(body) || Object.keys(body).length !== 3 ||
      !Object.prototype.hasOwnProperty.call(body, 'code') ||
      !Object.prototype.hasOwnProperty.call(body, 'msg') ||
      !Object.prototype.hasOwnProperty.call(body, 'data')) {
    fail('CONTROL_API_ERROR', 'control API response wrapper is invalid');
  }
  if (typeof body.code !== 'string' || body.code !== '0000') {
    fail('CONTROL_API_ERROR', 'control API request failed');
  }
  if (typeof body.msg !== 'string') {
    fail('CONTROL_API_ERROR', 'control API response wrapper is invalid');
  }
  return normalizeKeys(body.data);
}

function bankFailure(httpStatus: number, body: unknown): ContractBoundaryError {
  if (isObject(body) && typeof body.error_code === 'string' &&
      BANK_ERROR_STATUS[body.error_code] === httpStatus) {
    return new ContractBoundaryError(body.error_code, 'bank request failed', httpStatus);
  }
  return new ContractBoundaryError('HTTP_ERROR', 'bank request failed', httpStatus);
}

function assertSnakeDto(value: unknown): void {
  if (Array.isArray(value)) {
    for (const item of value) assertSnakeDto(item);
  } else if (isObject(value)) {
    for (const [key, item] of Object.entries(value)) {
      if (!/^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/.test(key)) {
        fail('SCHEMA_INVALID', 'bank response must use canonical snake_case keys');
      }
      assertSnakeDto(item);
    }
  }
}

export function normalizeBank(httpStatus: number, body: unknown): Record<string, unknown> {
  if (typeof httpStatus !== 'number' || !Number.isInteger(httpStatus)) {
    fail('HTTP_ERROR', 'bank HTTP status is invalid');
  }
  if (httpStatus !== 200) throw bankFailure(httpStatus, body);
  if (!isObject(body) || Object.keys(body).length === 0) {
    fail('SCHEMA_INVALID', 'bank response must be a nonempty raw object DTO');
  }
  if (Object.prototype.hasOwnProperty.call(body, 'code')) {
    fail('CONTROL_API_ERROR', 'bank endpoint returned a framework wrapper');
  }
  assertSnakeDto(body);
  return body;
}
