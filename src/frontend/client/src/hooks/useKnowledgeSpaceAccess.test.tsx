import { act, renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider, focusManager, onlineManager } from '@tanstack/react-query';
import type { PropsWithChildren } from 'react';
import { checkResourceAction } from '~/api/permission';
import { useKnowledgeSpaceAccess } from './useKnowledgeSpaceAccess';
import { RESTORED_KNOWLEDGE, useConversationKnowledge } from './useConversationKnowledge';

let mockUser = 'sara6';
jest.mock('./AuthContext', () => ({ useAuthContext: () => ({ user: { id: mockUser } }) }));
jest.mock('./useLocalize', () => ({ __esModule: true,
  default: () => (key: string, args?: { names: string }) => `${key}${args?.names ? `: ${args.names}` : ''}`,
}));
jest.mock('~/api/permission', () => ({ checkResourceAction: jest.fn() }));
const space = { id: '14', name: 'Approval space', type: 'space' as const, [RESTORED_KNOWLEDGE]: 'old' };
const other = { id: '15', name: 'Department space', type: 'space' as const, [RESTORED_KNOWLEDGE]: 'old' };
const org = { id: '11', name: 'Organization', type: 'org' as const };
function setup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: PropsWithChildren) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return { client, wrapper };
}
beforeEach(() => {
  mockUser = 'sara6'; localStorage.clear();
  jest.mocked(checkResourceAction).mockReset().mockResolvedValue({ allowed: true });
  focusManager.setFocused(true);
});
afterEach(() => { focusManager.setFocused(undefined); onlineManager.setOnline(undefined); });

test('restored revoked selection is excluded and the reason survives reload until reselection', async () => {
  localStorage.setItem('bs-conversation:sara6:knowledge:old', JSON.stringify([space]));
  jest.mocked(checkResourceAction).mockResolvedValue({ allowed: false });
  const useChatScope = () => {
    const saved = useConversationKnowledge(mockUser, 'old');
    return { ...saved, ...useKnowledgeSpaceAccess(saved.selectedOrgKbs, saved.restoredKnowledge, 'old') };
  };
  const first = renderHook(useChatScope, setup());
  expect(first.result.current.blocked).toBe(true);
  expect(first.result.current.message).toBe('');
  await waitFor(() => expect(first.result.current.message).toContain('knowledgeAccess.revoked'));
  expect(first.result.current.available).toEqual([]);
  expect(first.result.current.message).toContain(space.name);
  first.unmount();
  const second = renderHook(useChatScope, setup());
  await waitFor(() => expect(second.result.current.message).toContain('knowledgeAccess.revoked'));
  act(() => second.result.current.setSelectedOrgKbs([]));
  expect(second.result.current.available).toEqual([]);
  expect(second.result.current.blocked).toBe(false);
  expect(second.result.current.message).toBe('');
});

test('uses authoritative permission for department/direct grants and preserves organization selection', async () => {
  jest.mocked(checkResourceAction).mockImplementation(async ({ resource_id }) => ({ allowed: resource_id === '15' }));
  const { result } = renderHook(() => useKnowledgeSpaceAccess([space, other, org], [space, other, org], 'mixed'), setup());
  await waitFor(() => expect(result.current.message).toContain('knowledgeAccess.revoked'));
  expect(result.current.available).toEqual([other, org]);
  expect(checkResourceAction).toHaveBeenCalledWith(
    { resource_type: 'knowledge_space', resource_id: '15', action: 'visible' }, expect.anything());
});

test('checks restored selections once and skips revalidation on focus or reconnect', async () => {
  const { result } = renderHook(() => useKnowledgeSpaceAccess([space], [space], 'old'), setup());
  await waitFor(() => expect(result.current.blocked).toBe(false));
  jest.mocked(checkResourceAction).mockResolvedValue({ allowed: false });
  await act(async () => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  expect(checkResourceAction).toHaveBeenCalledTimes(1);
  expect(result.current.available).toEqual([space]);
});

test('editing a restored space tag while the permission check is pending preserves the check', async () => {
  let resolveCheck: (value: { allowed: boolean }) => void = () => {};
  jest.mocked(checkResourceAction).mockImplementationOnce(() => new Promise((resolve) => { resolveCheck = resolve; }));
  const view = renderHook(({ selection }) => useKnowledgeSpaceAccess(selection, [space], 'old'), {
    ...setup(), initialProps: { selection: [space] as Parameters<typeof useKnowledgeSpaceAccess>[0] },
  });
  view.rerender({ selection: [{ ...space, tag: { id: 7, name: 'Report' } }] });
  expect(view.result.current.blocked).toBe(true);
  await act(async () => resolveCheck({ allowed: false }));
  await waitFor(() => expect(view.result.current.available).toEqual([]));
  expect(checkResourceAction).toHaveBeenCalledTimes(1);
});

test('request failures keep intent, block sends, and retry on a new page open', async () => {
  jest.mocked(checkResourceAction).mockRejectedValue(new Error('offline'));
  const useAccess = () => useKnowledgeSpaceAccess([space], [space], 'old');
  const options = setup();
  const first = renderHook(useAccess, options);
  await waitFor(() => expect(options.client.getQueryCache().getAll()[0].state.status).toBe('error'));
  expect(first.result.current.message).toBe('');
  expect(first.result.current.available).toEqual([space]);
  expect(first.result.current.blocked).toBe(true);
  first.unmount();
  jest.mocked(checkResourceAction).mockResolvedValue({ allowed: true });
  const second = renderHook(useAccess, setup());
  await waitFor(() => expect(second.result.current.blocked).toBe(false));
});

test('late permission replies stay with their account and conversation', async () => {
  let resolveOld: (value: { allowed: boolean }) => void = () => {};
  jest.mocked(checkResourceAction).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
  const view = renderHook(({ scope, selection }) => useKnowledgeSpaceAccess(selection, selection, scope), {
    ...setup(), initialProps: { scope: 'old', selection: [space] },
  });
  mockUser = 'admin';
  view.rerender({ scope: 'new', selection: [other] });
  await waitFor(() => expect(view.result.current.blocked).toBe(false));
  await act(async () => resolveOld({ allowed: false }));
  expect(view.result.current.available).toEqual([other]);
  expect(view.result.current.message).toBe('');
});

test('empty and organization-only selections need no space permission request', () => {
  const { result } = renderHook(() => useKnowledgeSpaceAccess([org], [org], 'org'), setup());
  expect(result.current.blocked).toBe(false);
  expect(checkResourceAction).not.toHaveBeenCalled();
});

test('server-filtered defaults are usable without a separate permissions request', () => {
  const configured = { id: '14', name: 'Configured space', type: 'space' as const };
  const { result } = renderHook(() => useKnowledgeSpaceAccess([configured], [], 'new'), setup());
  expect(result.current.available).toEqual([configured]);
  expect(result.current.blocked).toBe(false);
  expect(checkResourceAction).not.toHaveBeenCalled();
});
