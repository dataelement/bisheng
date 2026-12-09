import { expect, it, vi } from 'vitest';
import { BrowserScopeSession, withManagementTenant } from './browserScope';

function tab(initial: Record<string, string> = {}) {
  const values = new Map(Object.entries(initial));
  const storage = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); },
  } as Storage;
  return { values, storage };
}

const identity = (user = 191) => ({user_id: user, home_tenant_id: 1, scope_tenant_id: 1, is_global_super: true, source: 'own'});

it('two tabs of one account keep independent selections across reloads', async () => {
  const a = tab();
  const b = tab();
  for (const [state, tenant] of [[a, 60], [b, 65]] as const) {
    const session = new BrowserScopeSession(state.storage);
    await session.ensure(async () => identity());
    session.accept({scope_tenant_id: tenant});
  }
  for (const [state, tenant] of [[a, 60], [b, 65]] as const) {
    const load = vi.fn(async (requested?: number) => ({...identity(), scope_tenant_id: requested ?? 1}));
    const session = new BrowserScopeSession(state.storage);
    expect((await session.ensure(load)).scope_tenant_id).toBe(tenant);
    expect(load.mock.calls).toEqual([[], [tenant]]);
  }
});

it('learns the real account before restoring a saved target', async () => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage);
  const load = vi.fn(async () => identity(192));
  expect((await session.ensure(load)).scope_tenant_id).toBe(1);
  expect(load).toHaveBeenCalledTimes(1);
});

it('logout clears only this tab and a reload does not restore the departed account', async () => {
  const a = tab({'bs:management-tenant:191': '60'});
  const b = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(a.storage);
  await session.ensure(async target => ({...identity(), scope_tenant_id: target ?? 1}));
  session.reset();
  expect(a.values.has('bs:management-tenant:191')).toBe(false);
  expect(b.values.get('bs:management-tenant:191')).toBe('65');
  expect(session.tenant).toBe(null);
});

it.each(['ordinary', 'credential'])('does not restore a browser preference for %s identity', async kind => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage);
  const load = vi.fn(async () => ({...identity(), is_global_super: kind !== 'ordinary', source: kind === 'credential' ? 'credential' : 'own'}));
  expect((await session.ensure(load)).scope_tenant_id).toBe(1);
  expect(load).toHaveBeenCalledTimes(1);
});

it('requires backend validation of restored targets and does not substitute Home on failure', async () => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage);
  const load = vi.fn(async (tenant?: number) => {
    if (tenant !== undefined) throw new Error('tenant disabled');
    return identity();
  });
  await expect(session.ensure(load)).rejects.toThrow('tenant disabled');
  expect(session.tenant).toBe(null);
  expect(state.values.get('bs:management-tenant:191')).toBe('65');
});

it('rejects an account change while confirming the saved target', async () => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage);
  await expect(session.ensure(async target => target ? {...identity(192), scope_tenant_id: target} : identity()))
    .rejects.toMatchObject({status_code: 19704});
  expect(session.tenant).toBe(null);
});

it('reconfirms the same target and leaves stored selection unchanged during a failed switch', async () => {
  const state = tab();
  const session = new BrowserScopeSession(state.storage);
  await session.ensure(async () => identity());
  session.accept({scope_tenant_id: 60});
  const finish = session.beginSwitch();
  expect(state.values.get('bs:management-tenant:191')).toBe('60');
  finish();
  const load = vi.fn(async tenant => ({...identity(), scope_tenant_id: tenant}));
  await session.reconfirm(load);
  expect(load).toHaveBeenCalledWith(60);
  expect(session.tenant).toBe(60);
});

it('sets one explicit WebSocket target without losing conversation or lease parameters', () => {
  const url = withManagementTenant('wss://test/workspace/api/v1/workflow/chat/flow?chat_id=x&flow_lease_id=y', 60);
  const revised = new URL(withManagementTenant(url, 65));
  expect(revised.searchParams.getAll('management_tenant_id')).toEqual(['65']);
  expect(revised.searchParams.get('chat_id')).toBe('x');
  expect(revised.searchParams.get('flow_lease_id')).toBe('y');
});


it('does not restore an old child selection after multi-tenancy is disabled', async () => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage);
  const load = vi.fn(async () => ({...identity(), can_select_tenant: false}));
  expect((await session.ensure(load)).scope_tenant_id).toBe(1);
  expect(load).toHaveBeenCalledTimes(1);
});

it('retires old identity switch barriers without releasing a new account switch', async () => {
  const session = new BrowserScopeSession(tab().storage);
  session.accept(identity());
  const old = session.beginSwitch();
  session.reset();
  session.accept({...identity(192), scope_tenant_id: 65});
  const current = session.beginSwitch();
  expect(old.isCurrent()).toBe(false);
  old();
  await expect(session.reconfirm(async () => identity(192))).rejects.toMatchObject({status_code: 19705});
  current();
  await session.reconfirm(async () => ({...identity(192), scope_tenant_id: 65}));
  expect(session.tenant).toBe(65);
});

it('home mode ignores and preserves the tab selection, but logout still clears it', async () => {
  const state = tab({'bs:management-tenant:191': '65'});
  const session = new BrowserScopeSession(state.storage, {home: true});
  const load = vi.fn(async (requested?: number) => ({...identity(), scope_tenant_id: requested ?? 1}));
  expect((await session.ensure(load)).scope_tenant_id).toBe(1);
  expect(load.mock.calls).toEqual([[]]);
  expect(session.tenant).toBe(1);
  expect(state.values.get('bs:management-tenant:191')).toBe('65');
  session.reset();
  expect(state.values.has('bs:management-tenant:191')).toBe(false);
});

it('home mode never writes a confirmed scope into the tab selection', async () => {
  const state = tab();
  const session = new BrowserScopeSession(state.storage, {home: true});
  await session.ensure(async () => identity());
  session.accept({...identity(), scope_tenant_id: 1});
  expect(state.values.size).toBe(0);
});
