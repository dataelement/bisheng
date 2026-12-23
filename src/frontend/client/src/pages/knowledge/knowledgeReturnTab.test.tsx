import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createMemoryRouter, Outlet, RouterProvider } from 'react-router-dom';
import type { ComponentProps } from 'react';
import Knowledge from './index';
import MainLayout from '~/layouts/MainLayout';
import { AliveScope } from 'react-activation';
import { KnowledgeSpaceSections as MockKnowledgeSpaceSections } from './sidebar/KnowledgeSpaceSections';
import { KnowledgeSpaceHeader as MockKnowledgeSpaceHeader } from './SpaceDetail/KnowledgeSpaceHeader';
import { SpaceRole, SpaceSortType as MockSpaceSortType, VisibilityType, type KnowledgeSpace } from '~/api/knowledge';
import { deleteSpaceApi, unsubscribeSpaceApi } from '~/api/knowledge';
const mockSpaceActionConfirm = jest.fn().mockResolvedValue(true);

jest.mock('~/api/knowledgeSpaceExit', () => ({
  resolveSpaceExitScope: async () => '1',
  getSpaceExitStatus: async (id: string) => ({ can_exit: id === 'joined', reason: id === 'joined' ? null : 'creator' }),
}));

jest.mock('~/components/Chat/desktopEmbedding', () => ({ isDesktopEmbedded: () => true }));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({ data: {} }) }));
jest.mock('~/api/apps', () => ({ getBysConfigApi: async () => ({ data: {} }) }));
jest.mock('~/components/Chat/Input/AgentToolSelector', () => ({ useAgentToolPreferences: () => undefined, useDailySkillPreferences: () => undefined }));
jest.mock('~/layouts/DesktopShellBridge', () => ({ DesktopShellBridge: () => null }));
jest.mock('~/layouts/WorkbenchAccessGuard', () => ({ __esModule: true, default: () => null }));
jest.mock('~/layouts/WorkbenchSidebar', () => ({ WorkbenchSidebar: () => null }));
jest.mock('~/layouts/UserPopMenu', () => ({ UserPopMenu: () => null }));
jest.mock('~/layouts/useWorkbenchNavLinks', () => ({ useWorkbenchNavLinks: () => ({ links: [] }) }));

const mockSpaces: KnowledgeSpace[] = ['department', 'created', 'joined'].map((id) => ({
  id, name: `${id} space`, createdAt: '2026-01-01', updatedAt: '2026-01-01', creator: '', role: SpaceRole.MEMBER, visibility: VisibilityType.PUBLIC,
} as KnowledgeSpace));
jest.mock('~/api/knowledge', () => ({
  ...jest.requireActual('~/api/knowledge'),
  getKnowledgeSpacePage: jest.fn(async (section: string) => ({
    rows: [mockSpaces[['department', 'mine', 'joined'].indexOf(section)]], total: 1,
  })),
  getMineSpacesApi: jest.fn(async () => [mockSpaces[1]]),
  getJoinedSpacesApi: jest.fn(async () => [mockSpaces[2]]),
  getDepartmentSpacesApi: jest.fn(async () => [mockSpaces[0]]),
  getSpaceInfoApi: jest.fn(async (id: string) => mockSpaces.find((space) => space.id === id)),
  deleteSpaceApi: jest.fn(),
  unsubscribeSpaceApi: jest.fn(async () => ({ status_code: 200 })),
}));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useWorkbenchMenuNames: () => ({ knowledge: 'Knowledge' }), usePrefersMobileLayout: () => false, useScrollRevealRef: () => ({ current: null }), useAuthContext: () => ({ user: { id: 'user' }, isUserLoading: false, logout: jest.fn() }) }));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 'user', plugins: ['knowledge_space'] }, isUserLoading: false }) }));
jest.mock('~/hooks/useEffectiveQuota', () => ({ useEffectiveQuota: () => ({ isOverQuota: () => false }) }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: jest.fn() }), useConfirm: () => mockSpaceActionConfirm }));
jest.mock('recoil', () => ({ useRecoilState: () => jest.requireActual('react').useState({}), useRecoilValue: () => ({}), useSetRecoilState: () => jest.fn() }));
jest.mock('~/store', () => ({ __esModule: true, default: { mobileSystemMenuOpenState: {} } }));
jest.mock('~/pages/appChat/store/atoms', () => ({ bishengConfState: {} }));
jest.mock('react-activation', () => ({ __esModule: true, ...jest.requireActual('react-activation'), useActivate: () => undefined, useUnactivate: () => undefined }));
jest.mock('~/utils', () => ({ cn: (...values: string[]) => values.filter(Boolean).join(' ') }));
jest.mock('./sidebar/SectionHeader', () => ({ SectionHeader: () => null }));
jest.mock('./KnowledgeSpacePreviewDrawer', () => ({ KnowledgeSpacePreviewDrawer: () => null }));
jest.mock('./KnowledgeSquare', () => ({ __esModule: true, default: () => null }));
jest.mock('./SpaceDetail/AiChat/KnowledgeAiBottomDock', () => ({ KnowledgeAiBottomDock: () => null }));
jest.mock('./SpaceDetail/SpaceBreadcrumb', () => ({ SpaceBreadcrumb: () => null }));
jest.mock('~/components/CopyShareLinkButton', () => ({ CopyShareLinkButton: () => null }));
jest.mock('./SpaceDetail/SpaceActionMenuItems', () => ({ SpaceActionMenuItems: () => null, getSpaceActionFlags: () => ({ hasAny: false }) }));
jest.mock('./hooks/useFileUpload', () => ({ useFileUpload: () => ({ uploadingFiles: [], duplicateFiles: [] }) }));
jest.mock('./hooks/useFileManager', () => ({
  useFileManager: () => {
    const { folderId } = jest.requireActual('react-router-dom').useParams();
    return { files: [], currentPath: folderId ? [{ id: folderId, name: 'Folder' }] : [], currentFolderId: folderId, loadFiles: jest.fn() };
  },
}));
// Keep real page navigation, home, Tabs and detail Back; isolate data-heavy children.
jest.mock('./sidebar/KnowledgeSpaceSidebar', () => ({
  KnowledgeSpaceSidebar: ({ onSpaceSelect }: { onSpaceSelect: (space: KnowledgeSpace) => void }) => (
    <MockKnowledgeSpaceSections
      sections={(['department', 'created', 'joined'] as const).map((type, index) => ({
        type, title: type, spaces: [mockSpaces[index]], collapsed: false, onToggle: jest.fn(), sortValue: MockSpaceSortType.UPDATE_TIME,
      }))}
      sortOptions={[]} onSortChange={jest.fn()}
      renderSpaceItem={(space) => <button key={space.id} onClick={() => onSpaceSelect(space)}>{space.name}</button>}
      onCreateSpace={jest.fn()} compactMode={false} mobilePageMode pageGrid
    />
  ),
}));
jest.mock('./SpaceDetail', () => ({
  KnowledgeSpaceContent: (props: ComponentProps<typeof MockKnowledgeSpaceHeader>) => (
    <><MockKnowledgeSpaceHeader {...props} selectedCount={0} />
      <button onClick={props.onLeaveSpace}>Leave {props.space.name}</button>
      <button onClick={() => props.onNavigateFolder('folder-1')}>Open folder</button></>
  ),
}));
// These routes use request metadata only; jsdom supplies no Fetch Request.
class NavigationRequest {
  constructor(public url: string, public init: RequestInit) {}
  get signal() { return this.init.signal; }
  get method() { return this.init.method || 'GET'; }
}
Object.defineProperty(globalThis, 'Request', { configurable: true, value: NavigationRequest });

function setup(path = '/knowledge', queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } } })) {
  const router = createMemoryRouter([{ element: <AliveScope><Outlet /></AliveScope>, children: [{ element: <MainLayout />, children: [
    { path: '/before', element: <div>Previous page</div> },
    { path: '/knowledge', element: <Knowledge /> },
    { path: '/knowledge/space/:spaceId', element: <Knowledge /> },
    { path: '/knowledge/space/:spaceId/folder/:folderId', element: <Knowledge /> },
  ] }] }], { initialEntries: ['/before', path], initialIndex: 1 });
  render(<QueryClientProvider client={queryClient}><RouterProvider router={router} /></QueryClientProvider>);
  return router;
}
beforeEach(() => {
  window.localStorage.clear();
  jest.spyOn(console, 'info').mockImplementation(() => undefined);
});
it('confirms and executes exit from the detail page without deleting the space', async () => {
  setup('/knowledge/space/joined?tab=joined');
  fireEvent.click(await screen.findByRole('button', { name: 'Leave joined space' }));
  await waitFor(() => expect(unsubscribeSpaceApi).toHaveBeenCalledWith('joined'));
  expect(deleteSpaceApi).not.toHaveBeenCalled();
  expect(mockSpaceActionConfirm).toHaveBeenLastCalledWith({
    title: 'com_knowledge.exit_space_short', description: 'com_knowledge.confirm_exit_space',
    confirmText: 'com_knowledge.exit_space_short', cancelText: 'com_knowledge.cancel',
  });
});
it('keeps the space and membership when exiting from detail is cancelled', async () => {
  const router = setup('/knowledge/space/joined?tab=joined');
  mockSpaceActionConfirm.mockResolvedValueOnce(false);
  const leaveButton = await screen.findByRole('button', { name: 'Leave joined space' });
  await act(async () => { fireEvent.click(leaveButton); });
  expect(mockSpaceActionConfirm).toHaveBeenCalled();
  expect(unsubscribeSpaceApi).not.toHaveBeenCalled();
  expect(deleteSpaceApi).not.toHaveBeenCalled();
  expect(router.state.location.pathname).toBe('/knowledge/space/joined');
});
it.each(['department', 'created', 'joined'])('returns to %s through the actual detail Back button', async (tab) => {
  const router = setup();
  fireEvent.mouseDown(await screen.findByRole('tab', { name: new RegExp(`home_next.${tab}`) }));
  fireEvent.click(await screen.findByRole('link', { name: `${tab} space` }));
  await waitFor(() => expect(router.state.location.pathname).toBe(`/knowledge/space/${tab}`));
  fireEvent.click(await screen.findByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('tabpanel', { name: new RegExp(`home_next.${tab}`) })).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: new RegExp(`home_next.${tab}`) })).toHaveAttribute('aria-selected', 'true');
  expect(router.state.location.pathname).toBe('/knowledge');
});
it('retains joined through folders and both levels of Back', async () => {
  const router = setup();
  fireEvent.mouseDown(await screen.findByRole('tab', { name: /home_next.joined/ }));
  fireEvent.click(await screen.findByRole('link', { name: 'joined space' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Open folder' }));
  await waitFor(() => expect(router.state.location.pathname).toBe('/knowledge/space/joined/folder/folder-1'));
  const folderBack = screen.getByRole('button', { name: 'com_ui_go_back' });
  // jsdom does not evaluate the responsive Tailwind rules.
  expect(folderBack).not.toHaveClass('max-[767px]:hidden');
  fireEvent.click(folderBack);
  await waitFor(() => expect(router.state.location.pathname).toBe('/knowledge/space/joined'));
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('tabpanel', { name: /home_next.joined/ })).toBeInTheDocument();
});
it('retains joined across browser Back and Forward', async () => {
  const router = setup();
  fireEvent.mouseDown(await screen.findByRole('tab', { name: /home_next.joined/ }));
  fireEvent.click(await screen.findByRole('link', { name: 'joined space' }));
  await screen.findByRole('button', { name: 'com_ui_go_back' });
  await act(async () => { await router.navigate(-1); });
  expect(await screen.findByRole('tabpanel', { name: /home_next.joined/ })).toBeInTheDocument();
  await act(async () => { await router.navigate(1); });
  fireEvent.click(await screen.findByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('tabpanel', { name: /home_next.joined/ })).toBeInTheDocument();
});
it.each(['joined', 'created'])('restores %s from a directly loaded detail URL', async (tab) => {
  setup(`/knowledge/space/${tab}?tab=${tab}`);
  fireEvent.click(await screen.findByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('tabpanel', { name: new RegExp(`home_next.${tab}`) })).toBeInTheDocument();
});
it.each(['', '?tab=unknown'])('uses the default tab for direct links with query %s', async (query) => {
  setup(`/knowledge/space/joined${query}`);
  fireEvent.click(await screen.findByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('tabpanel', { name: /home_next.all/ })).toBeInTheDocument();
});
it('preserves other query parameters and replaces tab-only history entries', async () => {
  const router = setup('/knowledge?source=menu');
  fireEvent.mouseDown(await screen.findByRole('tab', { name: /home_next.created/ }));
  fireEvent.mouseDown(screen.getByRole('tab', { name: /home_next.joined/ }));
  expect(new URLSearchParams(router.state.location.search).get('source')).toBe('menu');
  await act(async () => { await router.navigate(-1); });
  expect(screen.getByText('Previous page')).toBeInTheDocument();
});

it('restores the requested tab after leaving the cached knowledge module', async () => {
  const router = setup('/knowledge?tab=created');
  expect(await screen.findByRole('tabpanel', { name: /home_next.created/ })).toBeInTheDocument();
  await act(async () => { await router.navigate('/before'); });
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 1100)); });
  await act(async () => { await router.navigate('/knowledge?tab=joined'); });
  expect(await screen.findByRole('tabpanel', { name: /home_next.joined/ })).toBeInTheDocument();
});

it('retains the chosen sort when leaving and returning to the knowledge module', async () => {
  const router = setup();
  const sort = await screen.findByRole('combobox');
  fireEvent.keyDown(sort, { key: 'ArrowDown' });
  fireEvent.click(await screen.findByRole('option', { name: 'com_knowledge.home_next.sort_name' }));
  await act(async () => { await router.navigate('/before'); });
  expect(screen.getByText('Previous page')).toBeInTheDocument();
  await act(async () => { await router.navigate('/knowledge'); });
  expect(await screen.findByRole('combobox')).toHaveTextContent('com_knowledge.home_next.sort_name');
});


it('refreshes shared exit eligibility after detail execution is denied by a new organization grant', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: Infinity } } });
  const affected = ['space-exit-status', 'user', '1', 0, 'joined'];
  const unrelated = ['space-exit-status', 'user', '1', 0, 'other'];
  client.setQueryData(affected, { can_exit: true, reason: null });
  client.setQueryData(unrelated, { can_exit: true, reason: null });
  jest.mocked(unsubscribeSpaceApi).mockRejectedValueOnce({ status_code: 18080 });
  const router = setup('/knowledge/space/joined?tab=joined', client);
  fireEvent.click(await screen.findByRole('button', { name: 'Leave joined space' }));
  await waitFor(() => expect(client.getQueryState(affected)?.isInvalidated).toBe(true));
  expect(client.getQueryState(unrelated)?.isInvalidated).toBe(false);
  expect(router.state.location.pathname).toBe('/knowledge/space/joined');
});
