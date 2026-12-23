import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AppItem } from '~/@types/app';
import request from '~/api/request';
import { copyText } from '~/utils';
import { AgentCard } from './components/AgentCard';
import { ExplorePlaza } from './explore';

const mockShowToast = jest.fn();
const mockNavigate = jest.fn();
let mockCanHover = true;
let mockMobile = false;
let mockUserId = 'first';

// Keep the real card, menu, share permission hook and both list API adapters.
jest.mock('~/api/apps', () => ({ ...jest.requireActual('~/api/apps'), getHomeLabelApi: async () => ({ data: [{ id: 7, name: 'Finance' }] }) }));
jest.mock('~/api/request', () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() } }));
jest.mock('react-router-dom', () => ({ useLocation: () => ({ pathname: '/square' }), useNavigate: () => mockNavigate }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));
jest.mock('~/hooks', () => ({
  usePrefersMobileLayout: () => false, useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: mockUserId } }),
  useFinePointer: () => mockCanHover,
  useMediaQuery: (query: string) => query === '(max-width: 576px)' ? mockMobile :
    query === '(hover: hover) and (pointer: fine)' && mockCanHover,
}));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({}) }));
jest.mock('~/common', () => ({ NotificationSeverity: { SUCCESS: 'success', WARNING: 'warning' } }));
jest.mock('~/utils', () => ({ cn: (...args: unknown[]) => args.filter(Boolean).join(' '), copyText: jest.fn() }));
jest.mock('~/utils/convos', () => ({ dateKeys: {} }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => null }));
jest.mock('~/components/illustrations', () => ({ EmptyStateIllustration: () => null }));
jest.mock('~/components/Avator', () => () => null);
jest.mock('./components/AppSearchBar', () => ({ AppSearchBar: () => null }));
jest.mock('./components/MarkLabel', () => ({ __esModule: true, default: () => null }));
jest.mock('~/hooks/useAppRuntimeEnabled', () => ({ useAppRuntimeEnabled: () => true }));

function selectFinanceTab() {
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'Finance' }));
}

const hosted: AppItem = {
  id: 'a1', name: 'Report', flow_type: 35, slug: 'Data_01', app_state: 'online', description: '', user_id: '7', logo: '',
};
const page = (...apps: AppItem[]) => ({ status_code: 200, data: { data: apps, has_more: false } });
const mockGet = jest.mocked(request.get);
const mockPost = jest.mocked(request.post);
const shareLabel = 'com_app_share_app';
const entry = `${window.location.origin}/apps/Data_01/`;
const check = { action: 'share', resource_type: 'app', resource_id: hosted.id };

beforeAll(() => {
  Object.defineProperty(globalThis, 'IntersectionObserver', {
    configurable: true, value: class { observe() {} disconnect() {} },
  });
});

beforeEach(() => {
  mockMobile = false;
  mockCanHover = true;
  mockUserId = 'first';
  mockGet.mockReset().mockResolvedValue(page(hosted));
  mockPost.mockReset().mockResolvedValue({ status_code: 200, data: { allowed: true } });
  jest.spyOn(window, 'open').mockReturnValue(null);
});

function renderSquare() {
  const client = new QueryClient();
  return render(<ExplorePlaza />, {
    wrapper: ({ children }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}

it.each([true, false])('checks hosted share on hover and only copies on click (success=%s)', async (success) => {
  if (success) jest.mocked(copyText).mockResolvedValueOnce();
  else jest.mocked(copyText).mockRejectedValueOnce(new Error('Clipboard disabled'));
  renderSquare();
  const card = await screen.findByTestId('app-card');
  expect(mockGet.mock.calls[0][1]?.params.include_hosted_can_share).toBeUndefined();
  expect(mockPost).not.toHaveBeenCalled();
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  fireEvent.mouseEnter(card);
  const share = await screen.findByRole('button', { name: shareLabel });
  expect(mockPost).toHaveBeenCalledWith('/api/v1/permissions/check', check, { skip403Redirect: true, showError: false });
  const start = screen.getByRole('button', { name: 'com_app_enter_app' });
  expect(share.nextElementSibling).toBe(start);
  fireEvent.click(share);
  await waitFor(() => expect(mockShowToast).toHaveBeenCalledWith(success
    ? { message: 'com_app_share_link_copied', severity: 'success' }
    : { message: 'com_app_share_link_copy_failed', severity: 'warning' }));
  expect(mockShowToast).toHaveBeenCalledTimes(1);
  expect(copyText).toHaveBeenCalledWith(entry);
  expect(window.open).not.toHaveBeenCalled();
  expect(mockNavigate).not.toHaveBeenCalled();
  expect(mockPost).toHaveBeenCalledTimes(1);

  fireEvent.click(start);
  expect(window.open).toHaveBeenCalledWith('/apps/Data_01', '_blank', 'noopener');
  expect(mockPost).toHaveBeenLastCalledWith('/api/v1/workstation/app/used/record', { flow_id: hosted.id });
  expect(copyText).toHaveBeenCalledTimes(1);
});

it('drops a prior allow on a same-ID list reload even when the new catalog check fails', async () => {
  renderSquare();
  const card = await screen.findByTestId('app-card');
  fireEvent.mouseEnter(card);
  await screen.findByText(shareLabel);
  mockGet.mockResolvedValueOnce(page({ ...hosted, name: 'Reloaded' }));
  mockPost.mockResolvedValueOnce({ status_code: 25001, status_message: 'Unknown action' });
  selectFinanceTab();
  await screen.findByText('Reloaded');
  expect(screen.getByTestId('app-card')).toBe(card);
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  await act(async () => { fireEvent.mouseEnter(screen.getByTestId('app-card')); });
  expect(mockPost).toHaveBeenCalledTimes(2);
  expect(mockPost).toHaveBeenLastCalledWith('/api/v1/permissions/check', check, { skip403Redirect: true, showError: false });
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  expect(screen.getByText('com_app_enter_app')).toBeInTheDocument();
  expect(mockShowToast).not.toHaveBeenCalled();
});

it('hides an old touch allow while the category filter reloads the same card', async () => {
  mockCanHover = false;
  let finish: (result: ReturnType<typeof page>) => void = () => {};
  mockGet.mockResolvedValueOnce(page({ ...hosted, can_share: true }))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  renderSquare();
  await screen.findByText(shareLabel);
  const card = screen.getByTestId('app-card');
  selectFinanceTab();
  expect(screen.getByTestId('app-card')).toBe(card);
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  await act(async () => { finish(page({ ...hosted, can_share: false })); });
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

it('ignores a late allow from the previous list while the same ID is checked again', async () => {
  let allowOld: (result: { data: { allowed: boolean } }) => void = () => {};
  mockPost.mockImplementationOnce(() => new Promise(resolve => { allowOld = resolve; }))
    .mockResolvedValueOnce({ data: { allowed: false } });
  renderSquare();
  fireEvent.mouseEnter(await screen.findByTestId('app-card'));
  expect(mockPost).toHaveBeenCalledTimes(1);
  mockGet.mockResolvedValueOnce(page({ ...hosted, name: 'Reloaded' }));
  selectFinanceTab();
  await screen.findByText('Reloaded');
  fireEvent.mouseEnter(screen.getByTestId('app-card'));
  expect(mockPost).toHaveBeenCalledTimes(2);
  await act(async () => { allowOld({ data: { allowed: true } }); });
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
});

it('reloads for a new account without exposing the previous share decision', async () => {
  const view = renderSquare();
  fireEvent.mouseEnter(await screen.findByTestId('app-card'));
  await screen.findByText(shareLabel);
  mockUserId = 'second';
  mockGet.mockResolvedValueOnce(page({ ...hosted, can_share: false, name: 'Second user' }));
  view.rerender(<ExplorePlaza />);
  await screen.findByText('Second user');
  fireEvent.mouseEnter(screen.getByTestId('app-card'));
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  expect(mockPost).toHaveBeenCalledTimes(1);
});

it('reloads on pointer changes and ignores a late desktop page on wide touch screens', async () => {
  let resolveDesktop: (result: ReturnType<typeof page>) => void = () => {};
  mockGet.mockImplementationOnce(() => new Promise(resolve => { resolveDesktop = resolve; }))
    .mockResolvedValueOnce(page({ ...hosted, can_share: true }));
  const view = renderSquare();
  mockCanHover = false;
  view.rerender(<ExplorePlaza />);
  expect(await screen.findByRole('button', { name: shareLabel })).toBeInTheDocument();
  await act(async () => { resolveDesktop(page({ ...hosted, name: 'Stale' })); });
  expect(screen.queryByText('Stale')).not.toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

it('loads touch permissions on all and category tabs and isolates portaled menu clicks', async () => {
  mockMobile = true;
  mockCanHover = false;
  mockGet.mockResolvedValueOnce(page({ ...hosted, can_share: false }, { ...hosted, id: 'missing' }))
    .mockResolvedValueOnce(page({ ...hosted, can_share: true }));
  renderSquare();
  const cards = await screen.findAllByTestId('app-card');
  expect(mockGet).toHaveBeenCalledWith('/api/v1/chat/online', expect.objectContaining({
    params: expect.objectContaining({ include_hosted_can_share: true, limit: 20 }),
  }));
  for (const card of cards) fireEvent.mouseEnter(card);
  expect(screen.queryByRole('button', { name: 'com_workbench_sidebar.more' })).not.toBeInTheDocument();
  selectFinanceTab();
  const more = await screen.findByRole('button', { name: 'com_workbench_sidebar.more' });
  expect(mockGet).toHaveBeenLastCalledWith('/api/v1/chat/online', expect.objectContaining({
    params: expect.objectContaining({ include_hosted_can_share: true, limit: 20, tag_id: 7 }),
  }));
  const user = userEvent.setup();
  await user.pointer({ keys: '[TouchA]', target: more });
  await user.pointer({ keys: '[TouchA]', target: await screen.findByRole('menuitem', { name: shareLabel }) });
  expect(copyText).toHaveBeenCalledWith(entry);
  expect(window.open).not.toHaveBeenCalled();
  expect(mockNavigate).not.toHaveBeenCalled();
  expect(mockPost).not.toHaveBeenCalled();
});

it.each([
  { app_state: 'stopped' }, { app_state: undefined }, { slug: undefined }, { slug: '-invalid' }, { can_share: false },
] as const)('keeps entry but hides share and skips checks for %j', async (override) => {
  mockGet.mockResolvedValueOnce(page({ ...hosted, can_share: true, ...override }));
  renderSquare();
  fireEvent.mouseEnter(await screen.findByTestId('app-card'));
  if ('app_state' in override && override.app_state === 'stopped') {
    expect(screen.getByText('com_app_state_stopped')).toBeInTheDocument();
  }
  expect(screen.getByText('com_app_enter_app')).toBeInTheDocument();
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

it('refreshes touch share permission for the same hosted app under Uncategorized', async () => {
  mockCanHover = false;
  mockGet.mockResolvedValueOnce(page({ ...hosted, can_share: true }))
    .mockResolvedValueOnce(page({ ...hosted, name: 'Untagged', can_share: false }));
  renderSquare();
  await screen.findByText(shareLabel);
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_app_uncategorized' }));
  await screen.findByText('Untagged');
  expect(mockGet).toHaveBeenLastCalledWith('/api/v1/workstation/app/uncategorized', expect.objectContaining({
    params: expect.objectContaining({ include_hosted_can_share: true, limit: 20 }),
  }));
  expect(screen.queryByText(shareLabel)).not.toBeInTheDocument();
  expect(mockPost).not.toHaveBeenCalled();
});

it('does not check stopped, invalid, or non-sharing cards even without prefetch', () => {
  render(<QueryClientProvider client={new QueryClient()}>
    <AgentCard agent={{ ...hosted, app_state: 'stopped' }} onStartChat={jest.fn()} onShare={jest.fn()} />
    <AgentCard agent={{ ...hosted, slug: 'a/b' }} onStartChat={jest.fn()} onShare={jest.fn()} />
    <AgentCard agent={hosted} onStartChat={jest.fn()} />
  </QueryClientProvider>);
  for (const card of screen.getAllByTestId('app-card')) fireEvent.mouseEnter(card);
  expect(mockPost).not.toHaveBeenCalled();
});

it.each([[5, 'assistant'], [10, 'workflow']] as const)('keeps type %s sharing on the chat route', async (flow_type, resource_type) => {
  mockGet.mockResolvedValueOnce(page({ ...hosted, flow_type, slug: undefined, app_state: undefined }));
  renderSquare();
  fireEvent.mouseEnter(await screen.findByTestId('app-card'));
  fireEvent.click(await screen.findByRole('button', { name: shareLabel }));
  expect(mockPost).toHaveBeenCalledWith('/api/v1/permissions/check', { ...check, resource_type }, { skip403Redirect: true });
  expect(copyText).toHaveBeenCalledWith(`${window.location.origin}${__APP_ENV__.BASE_URL}/share/app_a1_${flow_type}`);
  expect(mockNavigate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('com_app_start_chat'));
  expect(mockNavigate).toHaveBeenCalledWith(expect.stringContaining(`/app/a1/${flow_type}?`), expect.anything());
});

it('opens an external site through the authenticated entry without sharing or starting a conversation', async () => {
  mockGet.mockResolvedValue(page({ ...hosted, flow_type: 40, slug: undefined }));
  renderSquare();
  fireEvent.click(await screen.findByText('Report'));
  expect(window.open).toHaveBeenCalledWith(expect.stringMatching(/\/external-apps\/a1\/open$/), '_blank', 'noopener,noreferrer');
  expect(mockNavigate).not.toHaveBeenCalled();
  expect(screen.queryByText(shareLabel)).toBeNull();
});
