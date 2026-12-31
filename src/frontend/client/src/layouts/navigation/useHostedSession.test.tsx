/**
 * @jest-environment jsdom
 * @jest-environment-options {"url":"https://work.test/workspace/navigation/hosted/42"}
 */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { platformAuth } from '~/api/request';
import { redirectToLogin } from '~/utils/loginRedirect';
import { useHostedSession } from './useHostedSession';

jest.mock('~/utils/loginRedirect', () => ({ redirectToLogin: jest.fn() }));
jest.mock('~/api/request', () => ({ platformAuth: { refresh: jest.fn() } }));
const refresh = platformAuth.refresh as jest.Mock;
const config = (port: unknown = 8443, type = 'application/json') => ({
  ok: true, headers: { get: () => type }, json: async () => ({ port }),
});
function Page({ web = true }) {
  const { frame, origin, generation, notice, refresh } = useHostedSession('orders', web);
  return <>
    {origin !== null && <iframe key={generation} ref={frame} title="app" data-origin={origin} />}
    <button onClick={refresh}>{notice ?? 'ready'}</button>
  </>;
}
const app = () => screen.getByTitle('app') as HTMLIFrameElement;
const flush = async () => { await act(async () => { await Promise.resolve(); }); };
async function signal(origin = 'https://work.test:8443', source = app().contentWindow, slug = 'orders') {
  await act(async () => {
    window.dispatchEvent(new MessageEvent('message', { origin, source, data: { type: 'bisheng:hosted-login', slug } }));
  });
}
const nativeFetch = global.fetch;
beforeEach(() => {
  jest.useFakeTimers();
  jest.clearAllMocks();
  Object.assign(platformAuth, { snapshot: { session_id: 'one', refresh_mode: 'cookie',
    access_expires_at: new Date(Date.now() + 3600000).toISOString() }, requiresReload: false });
  global.fetch = jest.fn().mockResolvedValue(config());
  refresh.mockResolvedValue(true);
});
afterEach(() => {
  jest.useRealTimers();
  global.fetch = nativeFetch;
  document.cookie = 'bs_hosted_renew=; Secure; Path=/; Max-Age=0';
});

it.each([{ok: false, status: 404}, config(8443, 'text/html')])('never trusts an incompatible gateway', async value => {
  (fetch as jest.Mock).mockResolvedValue(value);
  render(<Page />);
  await flush();
  expect(app().dataset.origin).toBe('');
  expect(refresh).not.toHaveBeenCalled();
});
it('keeps desktop on the existing path', () => {
  render(<Page web={false} />);
  expect(app().dataset.origin).toBe('');
  expect(fetch).not.toHaveBeenCalled();
});
it('checks frame, origin and slug and stops repeated rejected documents', async () => {
  render(<Page />);
  expect(screen.queryByTitle('app')).toBeNull();
  await flush();
  const original = app();
  expect(original.dataset.origin).toBe('https://work.test:8443');
  await signal('https://other.test:8443');
  await signal(undefined, window);
  await signal(undefined, undefined, 'other');
  expect(refresh).toHaveBeenCalledTimes(1);
  await signal();
  const renewed = app();
  expect(renewed).not.toBe(original);
  await signal();
  expect(app()).toBe(renewed);
  expect(screen.getByText('blocked')).toBeInTheDocument();
  expect(redirectToLogin).not.toHaveBeenCalled();
});
it('coalesces API hints, preserves the iframe and does not replay business actions', async () => {
  render(<Page />);
  await flush();
  const original = app();
  document.cookie = 'bs_hosted_renew=orders; Secure; Path=/';
  await act(async () => { jest.advanceTimersByTime(5000); });
  expect(screen.getByText('interrupted')).toBeInTheDocument();
  expect(app()).toBe(original);
  expect(refresh).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenCalledTimes(1);
});
it('renews near expiry without removing the live document', async () => {
  render(<Page />);
  await flush();
  const original = app();
  await act(async () => { jest.advanceTimersByTime(3540000); });
  expect(refresh).toHaveBeenCalledTimes(2);
  expect(app()).toBe(original);
});
it('retries platform failures without redirecting or losing input', async () => {
  render(<Page />);
  await flush();
  const original = app();
  refresh.mockRejectedValueOnce({ status: 503, retryable: true });
  await signal();
  expect(app()).toBe(original);
  fireEvent.click(screen.getByText('failed'));
  await flush();
  expect(app()).not.toBe(original);
  expect(redirectToLogin).not.toHaveBeenCalled();
});
it('hands off a definite expiry to the parent login helper', async () => {
  render(<Page />);
  await flush();
  refresh.mockImplementationOnce(async () => {
    platformAuth.snapshot = null;
    throw { status: 401, retryable: false };
  });
  await signal();
  expect(redirectToLogin).toHaveBeenCalledWith();
});
it('ignores a changed account and removes the observer on unmount', async () => {
  const { unmount } = render(<Page />);
  await flush();
  const original = app();
  platformAuth.requiresReload = true;
  await signal();
  expect(app()).toBe(original);
  unmount();
  platformAuth.requiresReload = false;
  await act(async () => { jest.advanceTimersByTime(3600000); });
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(redirectToLogin).not.toHaveBeenCalled();
});

it.each([config('8443'), config(443), { ok: false, status: 503 }])('retries the gateway and never embeds the platform on failure', async bad => {
  (fetch as jest.Mock).mockResolvedValueOnce(bad);
  render(<Page />);
  await flush();
  expect(screen.queryByTitle('app')).toBeNull();
  fireEvent.click(screen.getByText('gateway'));
  await flush();
  expect(app().dataset.origin).toBe('https://work.test:8443');
});
