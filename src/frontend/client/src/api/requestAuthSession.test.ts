/** @jest-environment-options {"url":"https://localhost:3080"} */
import { AuthSessionError } from '@bisheng/api-client';
import request, { managementStreamUrl, platformAuth, prepareBrowserHeaders } from './request';
import { logout as logoutUser } from './chat/data-service';
jest.mock('axios', () => {
  const actual = jest.requireActual<typeof import('axios')>('axios');
  const instance = actual.create();
  return { __esModule: true, ...actual, default: { ...actual, create: () => instance } };
});
jest.mock('~/utils/loginRedirect', () => ({ redirectToLogin: jest.fn() }));
jest.mock('i18next', () => ({ __esModule: true, default: { exists: () => false, t: (key: string) => key } }));
const transport = (jest.requireMock('axios') as typeof import('axios')).default.create();
const adapter = transport.defaults.adapter;
afterEach(() => { transport.defaults.adapter = adapter; jest.restoreAllMocks(); delete (window as unknown as Record<string, unknown>).BishengMobile; });
const metadata = { session_id: 'a'.repeat(32), access_expires_at: '2030-01-01T00:00:00Z',
  refresh_expires_at: '2030-03-01T00:00:00Z', session_expires_at: '2030-03-01T00:00:00Z',
  refresh_mode: 'cookie' as const, delivery_state: 'BOUND' as const, csrf_token: 'csrf' };
beforeEach(() => {
  platformAuth.requiresReload = false;
  document.cookie = `platform_session_hint=${metadata.session_id}; Path=/`;
});
it.each([200, 401])('does not renew or redirect a late HTTP %s auth failure while logout is pending', async status => {
  let finish: (() => void) | undefined;
  const completion = new Promise<void>(resolve => { finish = resolve; });
  const revoke = jest.spyOn(platformAuth, 'logout').mockImplementation(() => {
    platformAuth.snapshot = null;
    return completion;
  });
  const refresh = jest.spyOn(platformAuth, 'refresh').mockResolvedValue(true);
  transport.defaults.adapter = async config => {
    const response = { config, status, statusText: 'Expired', headers: {}, data: { status_code: 10651 } };
    if (status === 401) throw Object.assign(new Error('Expired'), { config, response });
    return response;
  };
  const pending = Promise.all([logoutUser(), logoutUser()]);
  try {
    expect(revoke).toHaveBeenCalledTimes(1);
    await expect(request.get('/test')).rejects.toMatchObject({ status_code: 10651 });
    expect(refresh).not.toHaveBeenCalled();
    expect(jest.requireMock('~/utils/loginRedirect').redirectToLogin).not.toHaveBeenCalled();
  } finally {
    finish?.();
    await pending;
  }
});
it('restores normal refresh handling after an unconfirmed logout has settled', async () => {
  const failure = new Error('remote revocation unavailable');
  jest.spyOn(platformAuth, 'logout').mockRejectedValue(failure);
  await expect(logoutUser()).rejects.toBe(failure);
  platformAuth.snapshot = metadata;
  const refresh = jest.spyOn(platformAuth, 'refresh').mockResolvedValue(true);
  let calls = 0;
  transport.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {},
    data: ++calls === 1 ? { status_code: 10651 } : { status_code: 200, data: { ok: true } } });
  expect(await request.get('/test')).toMatchObject({ data: { ok: true } });
  expect(refresh).toHaveBeenCalledTimes(1);
});
it.each([200, 401])('recovers Access expiry with HTTP %s through one shared refresh and one retry', async status => {
  const refresh = jest.spyOn(platformAuth, 'refresh').mockResolvedValue(true);
  let calls = 0;
  transport.defaults.adapter = async config => {
    if (++calls > 1) return { config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 200, data: { ok: true } } };
    const response = { config, status, statusText: 'Expired', headers: {}, data: { status_code: 10651 } };
    if (status === 401) throw Object.assign(new Error('Expired'), { config, response });
    return response;
  };
  expect(await request.get('/test')).toMatchObject({ data: { ok: true } });
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(calls).toBe(2);
});
it('retains authentication when refresh returns a real HTTP 503', async () => {
  platformAuth.snapshot = metadata;
  jest.spyOn(platformAuth, 'refresh').mockRejectedValue(new AuthSessionError(503, 10659, 'auth_service_unavailable', true));
  transport.defaults.adapter = async config => { throw Object.assign(new Error('Expired'), { config,
    response: { config, status: 401, data: { status_code: 10651 } } }); };
  await expect(request.get('/test')).rejects.toMatchObject({ status: 503, retryable: true });
  expect(platformAuth.snapshot).toEqual(metadata);
});
it('asks the mobile host to reconnect without an empty Refresh or login redirect', async () => {
  const postMessage = jest.fn();
  Object.assign(window, { BishengMobile: { postMessage } });
  platformAuth.snapshot = { ...metadata, refresh_mode: 'host' };
  const refresh = jest.spyOn(platformAuth, 'refresh');
  transport.defaults.adapter = async config => { throw Object.assign(new Error('Expired'), { config,
    response: { config, status: 401, data: { status_code: 10651 } } }); };
  await expect(request.get('/test')).rejects.toBeDefined();
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(postMessage).toHaveBeenCalledWith('{"type":"platform_auth_refresh_required"}');
  expect(jest.requireMock('~/utils/loginRedirect').redirectToLogin).not.toHaveBeenCalled();
});
it('does not inject management context into credential-owned auth requests', async () => {
  transport.defaults.adapter = async config => {
    expect(config.headers.has('X-Management-Tenant')).toBe(false);
    return { config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 200, data: { csrf_token: 'csrf' } } };
  };
  expect(await request.get('/api/v1/auth/csrf')).toMatchObject({ data: { csrf_token: 'csrf' } });
});
it('uses the canonical root authentication path so the workspace base cannot exclude Refresh cookies', async () => {
  const previousBase = transport.defaults.baseURL;
  const previousLocks = navigator.locks;
  Object.defineProperty(navigator, 'locks', { configurable: true, value: {
    request: (_name: unknown, _options: unknown, callback: () => unknown) => callback(),
  } });
  transport.defaults.baseURL = '/workspace/';
  transport.defaults.adapter = async config => {
    expect(config.url).toBe('/api/v1/auth/session');
    expect(config.baseURL).toBe(window.location.origin);
    expect(config.headers.has('X-Management-Tenant')).toBe(false);
    return { config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 200, data: metadata } };
  };
  try { await expect(platformAuth.initialize(true)).resolves.toMatchObject({ session_id: metadata.session_id }); }
  finally {
    transport.defaults.baseURL = previousBase;
    Object.defineProperty(navigator, 'locks', { configurable: true, value: previousLocks });
  }
});

it('blocks an old tab business write without sending it under the new account', async () => {
  platformAuth.snapshot = metadata;
  document.cookie = `platform_session_hint=${'b'.repeat(32)}; Path=/`;
  const adapter = jest.fn();
  transport.defaults.adapter = adapter;
  await expect(request.post('/test', { draft: 'old account' })).rejects.toMatchObject({ reason: 'session_changed' });
  expect(adapter).not.toHaveBeenCalled();
  expect(platformAuth.snapshot).toEqual(metadata);
  expect(document.cookie).toContain('b'.repeat(32));
});

it('blocks old-tab SSE preparation and new EventSource connections after an account switch', async () => {
  platformAuth.snapshot = metadata;
  document.cookie = `platform_session_hint=${'b'.repeat(32)}; Path=/`;
  await expect(prepareBrowserHeaders('POST', '/api/v1/chat/stream')).rejects.toMatchObject({ reason: 'session_changed' });
  expect(() => managementStreamUrl('/api/v1/chat/stream')).toThrow(AuthSessionError);
});

it('recovers a native GET through the host once without browser refresh or a redirect', async () => {
  history.replaceState(null, '', '/org/workspace/team/workspace/c/new?bsNativeCookie=1');
  const send = (type: string, seq: number) => window.dispatchEvent(new CustomEvent('bisheng:native-auth', { detail: { type, seq } }));
  let calls = 0;
  const notified: string[] = [];
  const paths: string[] = [];
  const workspace = '/org/workspace/team/workspace';
  Object.assign(window, { BishengNativeAuth: { workspacePath: workspace, postMessage(value: string) {
    const { type, seq } = JSON.parse(value);
    notified.push(type);
    if (type === 'ready') send('sessionUpdated', 1);
    if (type === 'identityReady') send('sessionAccepted', seq);
    if (type === 'refreshRequired') send('sessionUpdated', seq + 1);
  } } });
  jest.resetModules();
  const { default: client, platformAuth: auth, managementStreamUrl: streamUrl } = await import('./request');
  const adapter = (jest.requireMock('axios') as typeof import('axios')).default.create();
  adapter.defaults.adapter = async config => {
    const native = { ...metadata, refresh_mode: 'native', user: { id: 11 }, tenant: { id: 24 } };
    paths.push(new URL(adapter.getUri(config), location.origin).pathname);
    const session = config.url === '/api/v1/auth/session';
    if (!session && ++calls === 1) throw Object.assign(new Error('Expired'), { config, response: {
      config, status: 401, data: { status_code: 10651 } } });
    return { config, status: 200, statusText: 'OK', headers: {},
      data: { status_code: 200, data: session ? native : { ok: true } } };
  };
  try {
    await auth.initialize();
    history.replaceState(null, '', workspace + '/c/new');
    const user = '/api/v1/user/info';
    expect(await client.get(user)).toMatchObject({ data: { ok: true } });
    expect(calls).toBe(2);
    await client.get(workspace + user);
    await client.get('/workspace' + user);
    const session = '/org/workspace/team/api/v1/auth/session';
    expect(paths).toEqual([session, workspace + user, session, workspace + user, workspace + user, workspace + user]);
    const socket = 'wss://' + location.host;
    expect(streamUrl(socket + '/workspace' + user)).toBe(socket + workspace + user);
    expect(streamUrl(socket + workspace + user)).toBe(socket + workspace + user);
    expect(streamUrl('wss://outside.invalid/workspace' + user)).toBe('wss://outside.invalid/workspace' + user);
    const { getRunEventsUrl } = await import('./runApi');
    expect(getRunEventsUrl('cid')).toBe(workspace + '/api/v1/workstation/conversations/cid/events');
    expect(notified).toEqual(['ready', 'identityReady', 'refreshRequired', 'identityReady']);
    expect(jest.requireMock('~/utils/loginRedirect').redirectToLogin).not.toHaveBeenCalled();
  } finally {
    auth.dispose();
    history.replaceState(null, '', '/');
    delete (window as unknown as Record<string, unknown>).BishengNativeAuth;
  }
});
