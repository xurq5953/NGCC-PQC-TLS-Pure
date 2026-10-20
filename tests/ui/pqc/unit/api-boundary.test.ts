import { beforeEach, describe, expect, it, vi } from 'vitest';

const { mockRequest } = vi.hoisted(() => ({ mockRequest: vi.fn() }));

vi.mock('@/service/request', () => ({ request: mockRequest }));

import { fetchRunResult, PqcControlError } from '@/service/pqc/api';

describe('PQC control HTTP boundary', () => {
  beforeEach(() => mockRequest.mockReset());

  it('waits for the prior read to settle and never starts an already closed queued scope', async () => {
    let finish!: (value: unknown) => void;
    mockRequest.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const id = '11111111-1111-4111-8111-111111111111';
    const first = fetchRunResult(id);
    const closed = new AbortController();
    const skipped = fetchRunResult(id, { signal: closed.signal }).catch(error => error);
    closed.abort();
    expect(mockRequest).toHaveBeenCalledTimes(1);
    finish({ response: { status: 200, data: { code: '0000', msg: 'ok', data: null } }, error: null });
    await expect(first).resolves.toBeNull();
    expect(await skipped).toMatchObject({ name: 'AbortError' });
    expect(mockRequest).toHaveBeenCalledTimes(1);
    mockRequest.mockResolvedValue({ response: { status: 200, data: { code: '0000', msg: 'ok', data: null } }, error: null });
    await expect(fetchRunResult(id)).resolves.toBeNull();
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });

  it('preserves a null result as unavailable data instead of converting it to zero', async () => {
    mockRequest.mockResolvedValue({
      response: { status: 200, data: { code: '0000', msg: 'ok', data: null } },
      error: null
    });

    await expect(fetchRunResult('11111111-1111-4111-8111-111111111111')).resolves.toBeNull();
  });

  it('keeps the public reason on a 4400 business rejection', async () => {
    mockRequest.mockResolvedValue({
      response: {
        status: 200,
        data: { code: '4400', msg: 'run is not readable', data: { errorCode: 'RUN_NOT_FOUND' } }
      },
      error: null
    });

    const error = await fetchRunResult('11111111-1111-4111-8111-111111111111').catch(caught => caught);
    expect(error).toBeInstanceOf(PqcControlError);
    expect(error).toMatchObject({ code: 'RUN_NOT_FOUND' });
    expect((error as Error).message).toContain('run is not readable');
  });

  it('preserves the framework authentication code and HTTP status', async () => {
    mockRequest.mockResolvedValue({
      response: { status: 401, data: { code: '4010', msg: 'login required', data: null } },
      error: null
    });
    const error = await fetchRunResult('11111111-1111-4111-8111-111111111111').catch(caught => caught);
    expect(error).toBeInstanceOf(PqcControlError);
    expect(error).toMatchObject({ code: '4010', http_status: 401 });
    expect((error as Error).message).toContain('login required');
  });

  it('surfaces an HTTP failure as a control error and cancels the deferred toast', async () => {
    const cancelErrorMsg = vi.fn();
    const httpError = Object.assign(new Error('transport details'), { cancelErrorMsg });
    mockRequest.mockResolvedValue({
      response: { status: 502, data: { detail: 'upstream secret' } },
      error: httpError
    });

    const error = await fetchRunResult('11111111-1111-4111-8111-111111111111').catch(caught => caught);
    expect(error).toMatchObject({
      name: 'ContractBoundaryError',
      code: 'CONTROL_API_ERROR'
    });
    expect((error as Error).message).not.toContain('upstream secret');
    expect(cancelErrorMsg).toHaveBeenCalledOnce();
  });
});
