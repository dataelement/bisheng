import { beforeEach, afterEach, expect, it, vi } from 'vitest';
vi.mock('@bisheng/ui', () => ({ notification: { open: vi.fn() } }));
vi.mock('i18next', () => ({ default: { exists: () => false, t: (key: string) => key } }));
beforeEach(() => {
  vi.resetModules();
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value), removeItem: (key: string) => values.delete(key) });
  vi.stubGlobal('sessionStorage', { getItem: () => null, setItem: vi.fn(), removeItem: vi.fn() });
  vi.stubGlobal('navigator', { locks: { request: (_name: unknown, _options: unknown, callback: () => unknown) => callback() } });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });
const metadata = { session_id: 'a'.repeat(32), access_expires_at: '2030-01-01T00:00:00Z',
  refresh_expires_at: '2030-03-01T00:00:00Z', session_expires_at: '2030-03-01T00:00:00Z',
  refresh_mode: 'cookie' as const, delivery_state: 'BOUND' as const, csrf_token: 'csrf' };
it('routes web login through the shared cookie API without tenant headers or raw credentials', async () => {
  const { default: request, platformAuth } = await import('./request');
  const calls: string[] = [];
  request.defaults.baseURL = '/custom/';
  request.defaults.adapter = async config => {
    calls.push(config.url || '');
    if (config.url?.includes('/auth/')) {
      expect(config.headers.has('X-Management-Tenant')).toBe(false);
      expect(config.baseURL).toBe(window.location.origin);
    }
    return { config, status: 200, statusText: 'OK', headers: {},
      data: { status_code: 200, data: config.url?.endsWith('/login') ? metadata : { user_id: 1 } } };
  };
  localStorage.setItem('theme', 'dark');
  const { loginApi } = await import('./API/user');
  expect(await loginApi('person', 'encrypted')).toMatchObject({ user_id: 1 });
  expect(calls).toEqual(['/api/v1/auth/login', '/api/v1/user/info']);
  expect(localStorage.getItem('ws_token')).toBeNull();
  expect(localStorage.getItem('theme')).toBe('dark');
  platformAuth.dispose();
});
it('retries an expired business request once after the shared refresh', async () => {
  const { default: request, platformAuth } = await import('./request');
  const refresh = vi.spyOn(platformAuth, 'refresh').mockResolvedValue(true);
  let count = 0;
  request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {},
    data: ++count === 1 ? { status_code: 10651 } : { status_code: 200, data: { ok: true } } });
  expect(await request.get('/test')).toEqual({ ok: true });
  expect(refresh).toHaveBeenCalledOnce();
  expect(count).toBe(2);
  platformAuth.dispose();
});
it('does not refresh or redirect host-owned sessions with an empty credential', async () => {
  const { default: request, platformAuth } = await import('./request');
  platformAuth.snapshot = { ...metadata, refresh_mode: 'host' };
  const refresh = vi.spyOn(platformAuth, 'refresh');
  request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10651 } });
  await expect(request.get('/test')).rejects.toMatchObject({ reason: 'host_refresh_required' });
  expect(refresh).toHaveBeenCalledOnce();
  platformAuth.dispose();
});
it('keeps the selected session when refresh is temporarily unavailable', async () => {
  const { AuthSessionError } = await import('@bisheng/api-client');
  const { default: request, platformAuth } = await import('./request');
  platformAuth.snapshot = metadata as typeof platformAuth.snapshot;
  vi.spyOn(platformAuth, 'refresh').mockRejectedValue(new AuthSessionError(503, 10659, 'auth_service_unavailable', true));
  request.defaults.adapter = async config => ({ config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 10651 } });
  await expect(request.get('/test')).rejects.toMatchObject({ retryable: true });
  expect(platformAuth.snapshot).toEqual(metadata);
  platformAuth.dispose();
});

it('retries real HTTP 401 expiry and keeps the original transport configuration', async () => {
  const { default: request, platformAuth } = await import('./request');
  const refresh = vi.spyOn(platformAuth, 'refresh').mockResolvedValue(true);
  let count = 0;
  request.defaults.adapter = async config => {
    if (++count === 1) throw Object.assign(new Error('Expired'), { config, response: { config, status: 401, data: { status_code: 10651 } } });
    expect(config.headers.get('X-Test')).toBe('preserved');
    return { config, status: 200, statusText: 'OK', headers: {}, data: { status_code: 200, data: { ok: true } } };
  };
  expect(await request.get('/test', { headers: { 'X-Test': 'preserved' } })).toEqual({ ok: true });
  expect(refresh).toHaveBeenCalledOnce();
  expect(count).toBe(2);
  platformAuth.dispose();
});
it('does not retry a real HTTP 503 authentication failure as a password failure', async () => {
  const { AuthSessionError } = await import('@bisheng/api-client');
  const { default: request, platformAuth } = await import('./request');
  platformAuth.snapshot = metadata as typeof platformAuth.snapshot;
  vi.spyOn(platformAuth, 'refresh').mockRejectedValue(new AuthSessionError(503, 10659, 'auth_service_unavailable', true));
  request.defaults.adapter = async config => { throw Object.assign(new Error('Expired'), { config, response: { config, status: 401, data: { status_code: 10651 } } }); };
  await expect(request.get('/test')).rejects.toMatchObject({ status: 503, retryable: true });
  expect(platformAuth.snapshot).toEqual(metadata);
  platformAuth.dispose();
});

it('blocks business writes from an old page after another tab changes the selected account', async () => {
  const { default: request, platformAuth } = await import('./request');
  platformAuth.snapshot = metadata;
  document.cookie = `platform_session_hint=${'b'.repeat(32)}; Path=/`;
  const adapter = vi.fn();
  request.defaults.adapter = adapter;
  await expect(request.post('/test', { draft: 'old account' })).rejects.toMatchObject({ reason: 'session_changed' });
  expect(adapter).not.toHaveBeenCalled();
  expect(platformAuth.snapshot).toEqual(metadata);
  expect(document.cookie).toContain('b'.repeat(32));
  platformAuth.dispose();
});

it('does not clear the new shared login after a late old-account 401', async () => {
  const { default: request, platformAuth } = await import('./request');
  document.cookie = `platform_session_hint=${metadata.session_id}; Path=/`;
  platformAuth.snapshot = metadata;
  request.defaults.adapter = async config => {
    document.cookie = `platform_session_hint=${'b'.repeat(32)}; Path=/`;
    throw Object.assign(new Error('Old session ended'), { config, response: { config, status: 401, data: { status_code: 10653 } } });
  };
  await expect(request.get('/test')).rejects.toMatchObject({ reason: 'session_changed' });
  expect(document.cookie).toContain('b'.repeat(32));
  expect(platformAuth.snapshot).toEqual(metadata);
  platformAuth.dispose();
});

it('holds business traffic until acceptance, and never replays a native write after expiry', async () => {
  vi.stubGlobal('location', new URL('https://client.test/team/admin?bsNativeCookie=1'));
  const send = (type: string, seq: number) => window.dispatchEvent(new CustomEvent('bisheng:native-auth', { detail: { type, seq } }));
  const notify = vi.fn();
  vi.stubGlobal('BishengNativeAuth', { postMessage: notify });
  const { default: request, platformAuth, managementStreamUrl } = await import('./request');
  request.defaults.baseURL = '/team/';
  const calls: string[] = [];
  request.defaults.adapter = async config => {
    calls.push(new URL(request.getUri(config), location.origin).pathname);
    const data = config.url?.endsWith('/auth/session')
      ? { status_code: 200, data: { ...metadata, refresh_mode: 'native', user: { id: 11 }, tenant: { id: 24 } } }
      : config.url === '/test' ? { status_code: 10651 } : { status_code: 200, data: {} };
    return { config, status: 200, statusText: 'OK', headers: {}, data };
  };
  const startup = platformAuth.initialize();
  const read = request.get('/team/api/v1/user/info');
  document.cookie = 'platform_session_hint=' + metadata.session_id + '; Path=/';
  send('sessionUpdated', 1);
  await vi.waitFor(() => expect(notify).toHaveBeenCalledTimes(2));
  expect(calls).toEqual(['/team/api/v1/auth/session']);
  send('sessionAccepted', 1);
  await startup;
  await read;
  expect(managementStreamUrl('wss://client.test/api/v1/user/info')).toBe('wss://client.test/team/api/v1/user/info');
  await expect(request.post('/test', {})).rejects.toMatchObject({ reason: 'host_refresh_required' });
  expect(notify).toHaveBeenLastCalledWith('{"type":"refreshRequired","seq":1}');
  expect(calls).toEqual(['/team/api/v1/auth/session', '/team/api/v1/user/info', '/team/test']);
  platformAuth.dispose();
});
