import { beforeEach, expect, it, vi } from 'vitest';

vi.mock('@bisheng/ui', () => ({notification: {open: vi.fn()}}));
vi.mock('i18next', () => ({default: {exists: () => false, t: (key: string) => key}}));

beforeEach(() => {
  vi.resetModules();
  sessionStorage.clear();
  vi.spyOn(window, 'dispatchEvent').mockReturnValue(true);
});

async function transport(userId = 191) {
  const {default: request, managementStreamUrl, platformAuth} = await import('./request');
  const seen: {path?: string; tenant: unknown}[] = [];
  let failSwitch = false;
  let switchDelay: Promise<void> | undefined;
  request.defaults.adapter = async config => {
    const tenant = config.headers.get('X-Management-Tenant');
    const switching = config.url === '/api/v1/admin/tenant-scope';
    const proof = config.url?.startsWith('/api/v1/admin/request-scope');
    if (switching) await switchDelay;
    seen.push({path: config.url, tenant});
    const target = switching ? JSON.parse(config.data).tenant_id : Number(tenant ?? 1);
    return {config, status: 200, statusText: 'OK', headers: tenant ? {'x-management-tenant': String(tenant)} : {},
      data: switching && failSwitch ? {status_code: 19705, status_message: 'audit unavailable'} : {
        status_code: 200, data: proof || switching
          ? {user_id: userId, home_tenant_id: 1, is_global_super: true, scope_tenant_id: target, source: 'selected', expires_at: null}
          : {tenant: target},
      }};
  };
  return {request, seen, managementStreamUrl, platformAuth, failSwitch: () => {failSwitch = true;},
    setAccount: (next: number) => {userId = next;},
    delaySwitch: (pending: Promise<void>) => {switchDelay = pending;}};
}

it('restores this account preference only after identity and target confirmation', async () => {
  sessionStorage.setItem('bs:management-tenant:191', '65');
  const t = await transport();
  expect(await t.request.get('/api/v1/example')).toEqual({tenant: 65});
  expect(t.seen.map(row => row.tenant)).toEqual([undefined, '65', '65']);
});

it('does not inherit a different account selection', async () => {
  sessionStorage.setItem('bs:management-tenant:190', '65');
  const t = await transport();
  expect(await t.request.get('/api/v1/example')).toEqual({tenant: 1});
});

it('commits a successful switch locally, retains the old choice on failure, and clears on logout', async () => {
  const t = await transport();
  await t.request.get('/api/v1/example');
  const {setTenantScope} = await import('./API/admin');
  await setTenantScope(60);
  expect(sessionStorage.getItem('bs:management-tenant:191')).toBe('60');
  t.failSwitch();
  await expect(setTenantScope(65)).rejects.toBeTruthy();
  expect(sessionStorage.getItem('bs:management-tenant:191')).toBe('60');
  expect(await t.request.get('/api/v1/example')).toEqual({tenant: 60});
  t.platformAuth.invalidate();
  expect(sessionStorage.getItem('bs:management-tenant:191')).toBe(null);
});

it('rejects a stale explicitly pinned mutation before sending it', async () => {
  const t = await transport();
  await t.request.get('/api/v1/example');
  const before = t.seen.length;
  await expect(t.request.post('/api/v1/example', {}, {headers: {'X-Management-Tenant': '65'}}))
    .rejects.toMatchObject({status_code: 19704});
  expect(t.seen).toHaveLength(before);
});

it('uses the confirmed target in native WebSockets and preserves independent guest URLs', async () => {
  const t = await transport();
  await t.request.get('/api/v1/example');
  const {setTenantScope} = await import('./API/admin');
  await setTenantScope(65);
  expect(new URL(t.managementStreamUrl('ws://test/api/v1/workflow/chat/a?chat_id=b'))
    .searchParams.get('management_tenant_id')).toBe('65');
  expect(new URL(t.managementStreamUrl('ws://test/api/v1/llm/workbench/asr/ws'))
    .searchParams.get('management_tenant_id')).toBe('65');
  const events = new URL(t.managementStreamUrl('/api/v1/assistant/auto?task_id=a'));
  expect(events.searchParams.get('management_tenant_id')).toBe('65');
  expect(events.searchParams.get('task_id')).toBe('a');
  expect(new URL(t.managementStreamUrl('/api/v1/assistant/auto/description?assistant_id=a'))
    .searchParams.get('management_tenant_id')).toBe('65');
  const guest = 'ws://test/api/v3/workflow/chat/a';
  expect(t.managementStreamUrl(guest)).toBe(guest);
});

it('allows only one pending switch in a tab so an older response cannot replace a newer choice', async () => {
  const t = await transport();
  await t.request.get('/api/v1/example');
  let finish = () => {};
  t.delaySwitch(new Promise<void>(resolve => {finish = resolve;}));
  const {setTenantScope} = await import('./API/admin');
  const first = setTenantScope(60);
  await expect(setTenantScope(65)).rejects.toMatchObject({status_code: 19705});
  finish();
  await first;
  expect(sessionStorage.getItem('bs:management-tenant:191')).toBe('60');
  expect(t.seen.filter(row => row.path === '/api/v1/admin/tenant-scope')).toHaveLength(1);
});

it('does not commit an old switch response into a newly authenticated account', async () => {
  const t = await transport();
  await t.request.get('/api/v1/example');
  let finish = () => {};
  t.delaySwitch(new Promise<void>(resolve => {finish = resolve;}));
  const {setTenantScope} = await import('./API/admin');
  const oldSwitch = setTenantScope(60);
  await Promise.resolve();
  t.platformAuth.invalidate();
  t.setAccount(192);
  await t.request.get('/api/v1/example');
  finish();
  await expect(oldSwitch).rejects.toMatchObject({status_code: 19704});
  expect(sessionStorage.getItem('bs:management-tenant:192')).toBe('1');
  const {managementRequestScope} = await import('./managementScope');
  expect(managementRequestScope()).toBe(1);
});
