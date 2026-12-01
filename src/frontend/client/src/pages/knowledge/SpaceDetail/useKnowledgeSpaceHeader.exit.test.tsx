import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { useKnowledgeSpaceHeader } from './useKnowledgeSpaceHeader';
import type { UseKnowledgeSpaceHeaderOptions } from './knowledgeSpaceTypes';

const mockExitStatus = jest.fn();
const mockEnsure = jest.fn();
// Registered action codes only: `visible` is a base relation and is answered by
// the owner/admin shortcut with edit/delete/share/manage_permission instead.
const mockAction = jest.fn<boolean, [unknown, unknown, string]>((...args) => args[2] !== 'visible');
jest.mock('~/hooks', () => ({ useAuthContext: () => ({ user: { id: '7' } }), useVersionManagementEnabled: () => false }));
jest.mock('~/components/CopyShareLinkButton', () => ({ buildClientShareUrl: (path: string) => path }));
jest.mock('../hooks/useKnowledgeSpacePermissions', () => ({
  KNOWLEDGE_SPACE_ACTIONS: ['visible', 'edit', 'delete', 'share', 'manage_permission'],
  useKnowledgeSpaceActions: () => ({ actions: {}, ensureSpaceActions: mockEnsure }),
  hasKnowledgeSpaceAction: (actions: unknown, id: unknown, action: string) => mockAction(actions, id, action),
}));
jest.mock('~/api/knowledgeSpaceExit', () => ({ resolveSpaceExitScope: async () => '42', getSpaceExitStatus: (...args: unknown[]) => mockExitStatus(...args) }));
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>;
}
it.each([
  [true, null, true],
  [false, 'organization_grant', false],
  [false, 'creator', false],
  [false, 'no_personal_grant', false],
])('uses authoritative detail eligibility %s/%s', async (can_exit, reason, expected) => {
  mockExitStatus.mockResolvedValue({ can_exit, reason });
  const options = { space: { id: '3', role: 'admin', spaceKind: 'normal' }, selectedFiles: new Set(), onDeleteFile: jest.fn(), localize: (key: string) => key, showToast: jest.fn() } as unknown as UseKnowledgeSpaceHeaderOptions;
  const { result } = renderHook(() => useKnowledgeSpaceHeader(options), { wrapper });
  expect(result.current.canLeaveSpace).toBe(false);
  await waitFor(() => expect(mockExitStatus).toHaveBeenCalled());
  await waitFor(() => expect(result.current.canLeaveSpace).toBe(expected));
  expect(result.current.canDeleteSpace).toBe(false);
});

it('treats a view-only space as readable when my-permissions reports no button action', async () => {
  // A viewer holds only the `visible` base relation, so the my-permissions
  // summary is an empty list. The space payload is the one place `visible`
  // appears, and reading the space must key off it — otherwise a viewer is
  // treated as unable to read a space they were explicitly given, and every
  // read-only surface (the Wiki graph entrance) disappears for them.
  mockAction.mockReturnValue(false);
  mockExitStatus.mockResolvedValue({ can_exit: false, reason: 'no_personal_grant' });
  const options = {
    space: { id: '9', role: 'member', spaceKind: 'normal', actions: ['visible'] },
    selectedFiles: new Set(), onDeleteFile: jest.fn(), localize: (key: string) => key, showToast: jest.fn(),
  } as unknown as UseKnowledgeSpaceHeaderOptions;
  const { result } = renderHook(() => useKnowledgeSpaceHeader(options), { wrapper });
  await waitFor(() => expect(result.current.canReadSpace).toBe(true));
  // Read-only means read-only: no button action was reported, so none is granted.
  expect(result.current.canEditSpace).toBe(false);
  expect(result.current.canManageMembers).toBe(false);
  expect(result.current.canDeleteSpace).toBe(false);
});

it('stays fail-closed when neither the space nor my-permissions reports anything', async () => {
  mockAction.mockReturnValue(false);
  mockExitStatus.mockResolvedValue({ can_exit: false, reason: 'no_personal_grant' });
  const options = {
    space: { id: '10', role: 'member', spaceKind: 'normal', actions: [] },
    selectedFiles: new Set(), onDeleteFile: jest.fn(), localize: (key: string) => key, showToast: jest.fn(),
  } as unknown as UseKnowledgeSpaceHeaderOptions;
  const { result } = renderHook(() => useKnowledgeSpaceHeader(options), { wrapper });
  await waitFor(() => expect(mockExitStatus).toHaveBeenCalled());
  expect(result.current.canReadSpace).toBe(false);
  expect(result.current.canEditSpace).toBe(false);
});

it('treats a space as readable when only registered actions are reported', async () => {
  // Owner / tenant admin: no grant rows, so the summary answers with registered
  // actions (edit, share, ...) and never the `visible` base relation.
  mockAction.mockImplementation((...args) => args[2] !== 'visible');
  mockExitStatus.mockResolvedValue({ can_exit: true, reason: null });
  const options = { space: { id: '3', role: 'admin', spaceKind: 'normal' }, selectedFiles: new Set(), onDeleteFile: jest.fn(), localize: (key: string) => key, showToast: jest.fn() } as unknown as UseKnowledgeSpaceHeaderOptions;
  const { result } = renderHook(() => useKnowledgeSpaceHeader(options), { wrapper });
  await waitFor(() => expect(result.current.canReadSpace).toBe(true));
  expect(result.current.canReadSpaceTags).toBe(false);
});
