export {};

type RequestRecord = {url?: string; data?: string; headers: {get: (name: string) => unknown}};

jest.mock('axios', () => {
  const actual = jest.requireActual('axios');
  const instance = actual.create();
  return {__esModule: true, ...actual, default: {...actual, create: () => instance}};
});
jest.mock('~/utils/loginRedirect', () => ({redirectToLogin: jest.fn()}));
jest.mock('i18next', () => ({__esModule: true, default: {exists: () => false, t: (key: string) => key}}));

beforeEach(() => {jest.resetModules(); sessionStorage.clear();});

async function transport(userId = 191) {
  const api = await import('./request');
  const instance = (jest.requireMock('axios') as {default: {create: () => {defaults: {adapter?: (config: RequestRecord) => Promise<unknown>}}}}).default.create();
  const seen: RequestRecord[] = [];
  instance.defaults.adapter = async config => {
    seen.push(config);
    const requested = config.headers.get('X-Management-Tenant');
    const tenant = Number(requested ?? 1);
    const proof = config.url?.includes('/api/v1/admin/request-scope');
    return {config, status: 200, statusText: 'OK', headers: requested ? {'x-management-tenant': String(requested)} : {},
      data: {status_code: 200, data: proof
        ? {scope_tenant_id: tenant, user_id: userId, home_tenant_id: 1, is_global_super: true, source: 'selected'}
        : {tenant}}};
  };
  return {...api, seen};
}

it('restores the same tab selection when entering the workbench from the platform', async () => {
  sessionStorage.setItem('bs:management-tenant:191', '65');
  const t = await transport();
  await expect(t.default.get('/api/v1/example')).resolves.toMatchObject({data: {tenant: 65}});
  expect(t.seen.map(row => row.headers.get('X-Management-Tenant'))).toEqual([undefined, '65', '65']);
  expect(new URL(t.managementStreamUrl('ws://test/workspace/api/v1/workflow/chat/a?chat_id=b'))
    .searchParams.get('management_tenant_id')).toBe('65');
  const linsight = new URL(t.managementStreamUrl('ws://test/workspace/api/v1/linsight/workbench/task-message-stream?session_version_id=a'));
  expect(linsight.searchParams.get('management_tenant_id')).toBe('65');
  expect(linsight.searchParams.get('session_version_id')).toBe('a');
  expect(new URL(t.managementStreamUrl('ws://test/workspace/api/v1/llm/workbench/asr/ws'))
    .searchParams.get('management_tenant_id')).toBe('65');
  const events = new URL(t.managementStreamUrl('/workspace/api/v1/build/stream/a?chat_id=b'));
  expect(events.searchParams.get('management_tenant_id')).toBe('65');
  expect(events.searchParams.get('chat_id')).toBe('b');
});

it('does not inherit another account target and clears its own selection on logout', async () => {
  sessionStorage.setItem('bs:management-tenant:190', '65');
  const t = await transport();
  await expect(t.default.get('/api/v1/example')).resolves.toMatchObject({data: {tenant: 1}});
  t.platformAuth.invalidate();
  expect(sessionStorage.getItem('bs:management-tenant:191')).toBe(null);
});

it('rejects an old pinned mutation before transport and leaves guest WebSockets independent', async () => {
  const t = await transport();
  await t.default.get('/api/v1/example');
  const before = t.seen.length;
  await expect(t.default.post('/api/v1/example', {}, {headers: {'X-Management-Tenant': '65'}}))
    .rejects.toMatchObject({status_code: 19704});
  expect(t.seen).toHaveLength(before);
  const url = 'ws://test/workspace/api/v3/workflow/chat/a';
  expect(t.managementStreamUrl(url)).toBe(url);
});
