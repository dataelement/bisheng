import { act, renderHook } from '@testing-library/react';
import { platformAuth, prepareBrowserHeaders } from '~/api/request';
import useStreamChatSSE, { type StreamChatSSESubmission } from './useStreamChatSSE';

// Keep the real SSE library: its default constructor sends immediately.
jest.mock('~/api/request', () => ({
  platformAuth: { captureHostRequest: jest.fn(), recoverExpiredAccess: jest.fn() },
  prepareBrowserHeaders: jest.fn(), translateApiErrorMessage: () => '',
}));

const prepare = jest.mocked(prepareBrowserHeaders);
const requests: Array<{ headers: Record<string, string>; body: unknown }> = [];
const sent: XMLHttpRequest[] = [];
let requestHeaders = new WeakMap<XMLHttpRequest, Record<string, string>>();
let resolveScope: (headers: Record<string, string>) => void;
let rejectScope: (error: Error) => void;
const cleanups: Array<() => void> = [];

beforeEach(() => {
  requests.length = 0;
  sent.length = 0;
  jest.mocked(platformAuth.captureHostRequest).mockReset();
  jest.mocked(platformAuth.recoverExpiredAccess).mockReset();
  requestHeaders = new WeakMap();
  prepare.mockReturnValue(new Promise((resolve, reject) => { resolveScope = resolve; rejectScope = reject; }));
  jest.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
  jest.spyOn(XMLHttpRequest.prototype, 'open').mockImplementation(function (this: XMLHttpRequest) {
    requestHeaders.set(this, {});
  });
  jest.spyOn(XMLHttpRequest.prototype, 'setRequestHeader').mockImplementation(function (this: XMLHttpRequest, name, value) {
    requestHeaders.get(this)![name] = value;
  });
  jest.spyOn(XMLHttpRequest.prototype, 'send').mockImplementation(function (this: XMLHttpRequest, body) {
    sent.push(this);
    requests.push({ headers: { ...requestHeaders.get(this) }, body });
  });
});

afterEach(async () => {
  cleanups.splice(0).forEach(close => close());
  await act(async () => { await Promise.resolve(); });
  jest.restoreAllMocks();
});

function start() {
  const onError = jest.fn();
  const onEnd = jest.fn();
  const submission: StreamChatSSESubmission = {
    sseUrl: '/workspace/api/v1/channel/chat', payload: { question: 'Question' },
    onStart: jest.fn(), onMessage: jest.fn(), onFinal: jest.fn(), onError, onEnd,
  };
  const hook = renderHook(() => useStreamChatSSE(submission));
  cleanups.push(hook.unmount);
  return { close: hook.unmount, onError, onEnd };
}

function open(status: number) {
  const xhr = sent[sent.length - 1];
  Object.defineProperties(xhr, {
    status: { value: status, configurable: true },
    readyState: { value: XMLHttpRequest.HEADERS_RECEIVED, configurable: true },
  });
  xhr.dispatchEvent(new Event('readystatechange'));
  return xhr;
}
function expire() {
  const xhr = open(401);
  Object.defineProperty(xhr, 'response', { value: '{"status_code":10651}' });
  xhr.dispatchEvent(new Event('load'));
}

it('retries only a rejected mobile handshake with the same POST and tenant', async () => {
  jest.mocked(platformAuth.captureHostRequest).mockReturnValue(() => 'verified');
  jest.mocked(platformAuth.recoverExpiredAccess).mockResolvedValue(true);
  const handle = start();
  await act(async () => { resolveScope({ 'X-Management-Tenant': '25' }); });
  await act(async () => { expire(); });
  expect(requests).toHaveLength(2);
  expect(requests[1]).toEqual(requests[0]);
  expect(handle.onError).not.toHaveBeenCalled();
  await act(async () => { expire(); });
  expect(platformAuth.recoverExpiredAccess).toHaveBeenCalledTimes(1);
  expect(requests).toHaveLength(2);
  expect(handle.onEnd).toHaveBeenCalledTimes(1);
});

it('does not replay a stream that already opened successfully', async () => {
  jest.mocked(platformAuth.captureHostRequest).mockReturnValue(() => 'verified');
  const handle = start();
  await act(async () => { resolveScope({}); });
  await act(async () => { open(200); expire(); });
  expect(platformAuth.recoverExpiredAccess).not.toHaveBeenCalled();
  expect(requests).toHaveLength(1);
  expect(handle.onError).toHaveBeenCalledTimes(1);
});

it('does not send a stopped question after the update', async () => {
  jest.mocked(platformAuth.captureHostRequest).mockReturnValue(() => 'verified');
  jest.mocked(platformAuth.recoverExpiredAccess).mockResolvedValue(true);
  const handle = start();
  await act(async () => { resolveScope({}); });
  await act(async () => { expire(); handle.close(); });
  expect(platformAuth.recoverExpiredAccess).toHaveBeenCalledTimes(1);
  expect(requests).toHaveLength(1);
});

it('sends only once after the tenant proof is ready', async () => {
  start();
  expect(requests).toHaveLength(0);
  await act(async () => { resolveScope({ 'X-Management-Tenant': '25' }); });
  expect(requests).toHaveLength(1);
  expect(requests[0].headers).toMatchObject({ 'Content-Type': 'application/json', 'X-Management-Tenant': '25' });
});

it('never sends if canceled while waiting for the tenant', async () => {
  const handle = start();
  handle.close();
  await act(async () => { resolveScope({ 'X-Management-Tenant': '25' }); });
  expect(requests).toHaveLength(0);
});

it('reports tenant bootstrap failure without submitting a question', async () => {
  const handle = start();
  await act(async () => { rejectScope(new Error('scope unavailable')); });
  expect(requests).toHaveLength(0);
  expect(handle.onError).toHaveBeenCalledTimes(1);
  expect(handle.onEnd).toHaveBeenCalledTimes(1);
});
