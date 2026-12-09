import { useState, type ReactNode } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { createInstance } from 'i18next';
import { I18nextProvider } from 'react-i18next';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import type { ChannelSourcePreview } from '~/api/channels';
import translation from '~/locales/en/translation.json';
import Subscription from './index';

let mockMobile = true;
let mockHostHeader = false;
let mockEmpty = false;
let mockHasFollowedChannels = false;
let mockLoading = false;
let mockError: Error | null = null;
let mockRecommendations: { id: string; name: string; source_infos?: ChannelSourcePreview[] }[] = [];
const mockMenuOpen = jest.fn();
const mockToast = jest.fn();
const mockDetail = jest.fn(async (id: string) => ({
  id, name: `Channel ${id}`, actions: ['visible'], subscription_status: 'subscribed',
  creator_name: id === 'one' ? 'reader' : 'another user',
}));
const channel = { id: 'one', name: 'Channel one', description: 'Daily updates', creator: 'Channel owner', isPinned: true, unreadCount: 0, source_list: [], subChannels: [] };
const mockFollowedChannel = { ...channel, id: 'two', name: 'Followed channel' };
const mockUser = { username: 'reader', plugins: ['subscription'] };
const localize = (key: string) => key;
const noop = () => undefined;
const i18n = createInstance();

jest.mock('~/hooks', () => ({ useLocalize: () => localize, usePrefersMobileLayout: () => mockMobile, useWorkbenchMenuNames: () => ({ channel: 'Subscription' }) }));
jest.mock('~/hooks/useClientEnvironment', () => ({
  ...jest.requireActual('~/hooks/useClientEnvironment'),
  useClientEnvironment: () => ({ channel: 'web', capabilities: { hasHostChatHeader: mockHostHeader } }),
}));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: mockUser, isUserLoading: false }) }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockToast }) }));
jest.mock('~/hooks/useEffectiveQuota', () => ({ useEffectiveQuota: () => ({ isOverQuota: () => false }) }));
jest.mock('react-activation', () => ({ useActivate: noop, useUnactivate: noop }));
jest.mock('p-limit', () => () => (work: () => Promise<unknown>) => work());
jest.mock('recoil', () => ({ useSetRecoilState: () => mockMenuOpen, useRecoilValue: () => false }));
jest.mock('~/store', () => ({ __esModule: true, default: { mobileSystemMenuOpenState: 'menu' } }));
jest.mock('~/store/subscriptionLayout', () => ({ subscriptionMobileChannelDropdownOpenState: 'dropdown' }));
jest.mock('./hooks/useChannelLists', () => ({
  useChannelLists: () => ({
    created: { data: mockEmpty ? [] : [channel], isFetched: !mockLoading },
    subscribed: { data: mockHasFollowedChannels ? [mockFollowedChannel] : [], isFetched: !mockLoading },
    error: mockError,
    retry: noop,
  }),
}));
jest.mock('./hooks/useChannelStateRefresh', () => ({ refreshChannelState: noop, useChannelAccessGuard: noop, useChannelStateRefresh: noop }));
jest.mock('~/api/channels', () => ({
  getChannelDetailApi: (id: string) => mockDetail(id),
  getRecommendedChannelsApi: async () => ({ data: { data: mockRecommendations } }),
  SortType: { RECENT_UPDATE: 'recent' },
  ChannelRole: { MEMBER: 'member' },
}));
jest.mock('~/components/CopyShareLinkButton', () => ({ buildClientShareUrl: (path: string) => path }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => <div role="status">Loading</div> }));
jest.mock('~/components/illustrations', () => ({ EmptyStateIllustration: () => <svg data-testid="empty-illustration" /> }));
jest.mock('~/components/ApiRequestFailure', () => ({ ApiRequestFailure: ({ error }: { error: Error }) => <div role="alert">{error.message}</div> }));
jest.mock('~/mock/demo/DemoTag', () => ({ DemoTag: () => null }));
jest.mock('~/utils', () => ({ cn: (...parts: unknown[]) => parts.filter(Boolean).join(' ') }));
jest.mock('bisheng-icons', () => ({
  Filled: { Person: () => <svg />, Rss: () => <svg /> },
  Outlined: new Proxy({}, { get: () => () => <svg /> }),
}));
jest.mock('@bisheng/ui', () => ({
  Button: ({ children, onClick, 'aria-label': label }: { children: ReactNode; onClick: () => void; 'aria-label'?: string }) => (
    <button aria-label={label} onClick={onClick}>{children}</button>
  ),
  Badge: () => null,
  Tooltip: ({ children }: { children: ReactNode }) => children,
  UserAvatar: () => null,
}));
jest.mock('./ChannelLayout', () => ({ ChannelLayout: ({ channel: selected, onChannelSelect }: { channel: typeof channel; onChannelSelect: (value: null) => void }) => <div><h1>{selected.name} articles</h1><button onClick={() => onChannelSelect(null)}>Home</button></div> }));
jest.mock('../ChannelSquare', () => ({ __esModule: true, default: () => <h1>Channel square</h1> }));
jest.mock('./ChannelSquareTabs', () => ({ ChannelSquareTabs: ({ onChannelClick, onSquareClick }: { onChannelClick: () => void; onSquareClick: () => void }) => <nav><button onClick={onChannelClick}>Channels</button><button onClick={onSquareClick}>Square</button></nav> }));
jest.mock('./ChannelPreviewDrawer', () => ({
  ChannelPreviewDrawer: ({ open, channelId, onOpenChange }: { open: boolean; channelId: string; onOpenChange: (open: boolean) => void }) =>
    open ? <div role="dialog">{channelId}<button onClick={() => onOpenChange(false)}>Close preview</button></div> : null,
}));
jest.mock('./Article/FullScreenArticle', () => ({ __esModule: true, default: () => null }));
jest.mock('./Sidebar/ChannelSidebar', () => ({ ChannelSidebar: () => null }));

function Harness() {
  const location = useLocation();
  const navigate = useNavigate();
  const [queryClient] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } } }));
  return (
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={queryClient}>
        <output>{location.pathname}{location.search}</output>
        <button onClick={() => navigate(-1)}>Browser back</button>
        <Subscription />
      </QueryClientProvider>
    </I18nextProvider>
  );
}
function renderPage(path = '/channel') {
  return render(<MemoryRouter initialEntries={[path]}><Harness /></MemoryRouter>);
}
beforeAll(async () => {
  await i18n.init({ lng: 'en', resources: { en: { translation } } });
});
beforeEach(() => {
  mockHostHeader = false;
  mockMobile = true;
  mockEmpty = false;
  mockHasFollowedChannels = false;
  mockLoading = false;
  mockError = null;
  mockRecommendations = [];
});

it('lands on the mobile home without auto-selecting, opens a channel and returns home', async () => {
  renderPage();
  expect(screen.getByRole('heading', { name: 'com_subscription.created_by_me' })).toBeInTheDocument();
  expect(screen.getByText('Daily updates')).toBeInTheDocument();
  expect(screen.getByText('Channel owner')).toBeInTheDocument();
  expect(screen.queryByText('Channel one articles')).not.toBeInTheDocument();
  expect(mockDetail).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /Channel one/ }));
  expect(await screen.findByRole('heading', { name: 'Channel one articles' })).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('/channel/one');
  fireEvent.click(screen.getByRole('button', { name: 'Home' }));
  expect(await screen.findByRole('heading', { name: 'com_subscription.created_by_me' })).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('/channel');
});

it('offers only the cover entry on a previously pinned channel card', () => {
  renderPage();
  const card = within(screen.getByRole('article'));
  expect(card.getAllByRole('button')).toEqual([card.getByRole('button', { name: 'Channel one' })]);
});

it('supports a direct channel link and browser Back from a home card', async () => {
  renderPage('/channel/one');
  expect(await screen.findByRole('heading', { name: 'Channel one articles' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Home' }));
  fireEvent.click(await screen.findByRole('button', { name: /Channel one/ }));
  await screen.findByRole('heading', { name: 'Channel one articles' });
  fireEvent.click(screen.getByRole('button', { name: 'Browser back' }));
  expect(await screen.findByRole('heading', { name: 'com_subscription.created_by_me' })).toBeInTheDocument();
});

it('removes the square switcher but keeps global navigation and channel creation', async () => {
  renderPage();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'com_nav_open_sidebar' }));
  expect(mockMenuOpen).toHaveBeenCalledWith(true);
  fireEvent.click(screen.getByRole('button', { name: 'com_subscription.create_channel' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('/channel/create'));
});

it('retains an exit to home for legacy square deep links', async () => {
  renderPage('/channel?square=1');
  expect(await screen.findByRole('heading', { name: 'Channel square' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_go_back' }));
  expect(await screen.findByRole('heading', { name: 'com_subscription.created_by_me' })).toBeInTheDocument();
});

it('keeps discovery, loading and request failure states distinct', () => {
  mockMobile = false;
  mockEmpty = true;
  const page = renderPage();
  expect(screen.getByRole('button', { name: 'com_subscription.go_to_square' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'com_subscription.create_channel' })).toBeInTheDocument();
  mockLoading = true;
  page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  expect(screen.getByText('Loading')).toBeInTheDocument();
  mockLoading = false;
  mockError = new Error('Channels unavailable');
  page.rerender(<MemoryRouter><Harness /></MemoryRouter>);
  expect(screen.getByRole('alert')).toHaveTextContent('Channels unavailable');
});

it('shows recommendations and the inline plaza link when the desktop followed list is empty', async () => {
  mockMobile = false;
  mockRecommendations = [
    { id: 'one', name: 'My public recommendation', source_infos: [{ id: 'news', source_name: 'World News' }] },
    { id: 'two', name: 'Recommended channel two' },
    { id: 'three', name: 'Recommended channel three' },
  ];
  renderPage();
  const followed = within(screen.getByRole('heading', { name: 'com_subscription.followed_by_me' }).closest('section')!);
  const [recommendation] = await followed.findAllByRole('button', { name: 'My public recommendation' });
  expect(within(recommendation.closest('article')!).getByRole('img', { name: 'World News' })).toBeInTheDocument();
  expect(followed.queryByRole('button', { name: 'com_subscription.create_channel' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'com_subscription.create_channel' })).toBeInTheDocument();

  await act(async () => { fireEvent.click(recommendation); });
  expect(screen.getByRole('dialog')).toHaveTextContent('one');
  expect(mockDetail).toHaveBeenCalledWith('one');
  expect(screen.getByRole('status')).toHaveTextContent(/^\/channel$/);
  fireEvent.click(screen.getByRole('button', { name: 'Close preview' }));
  const plazaLink = followed.getByRole('link', { name: 'Go to the Channel Plaza' });
  expect(plazaLink.closest('p')).toHaveTextContent('No subscriptions yet. Go to the Channel Plaza');
  fireEvent.click(plazaLink);
  expect(screen.getByRole('status')).toHaveTextContent('/square?type=channel');
});

it('shows the illustration and plaza action when fewer than three recommendations qualify', async () => {
  mockMobile = false;
  mockRecommendations = [{ id: 'two', name: 'Recommended channel two' }];
  renderPage();
  expect(await screen.findByTestId('empty-illustration')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Go to the Channel Plaza' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Recommended channel two' })).not.toBeInTheDocument();
});

it('places the desktop actions beside their section titles', () => {
  mockMobile = false;
  mockHasFollowedChannels = true;
  renderPage();
  const pageHeader = screen.getByRole('heading', { name: 'Subscription' }).closest('header')!;
  expect(within(pageHeader).queryByRole('button')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Channel one/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Followed channel' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'com_nav_open_sidebar' })).not.toBeInTheDocument();

  const createdHeader = screen.getByRole('heading', { name: 'com_subscription.created_by_me' }).closest('header')!;
  const followedHeader = screen.getByRole('heading', { name: 'com_subscription.followed_by_me' }).closest('header')!;
  expect(within(createdHeader).getByRole('button', { name: 'com_subscription.create_channel' })).toBeVisible();
  fireEvent.click(within(followedHeader).getByRole('button', { name: 'com_subscription.go_to_square' }));
  expect(screen.getByRole('status')).toHaveTextContent('/square?type=channel');
});

it('keeps channel actions while omitting the native-owned home header', async () => {
  mockHostHeader = true;
  renderPage();
  expect(screen.queryByRole('heading', { name: 'Subscription' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'com_nav_open_sidebar' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Channel one/ }));
  expect(await screen.findByRole('heading', { name: 'Channel one articles' })).toBeVisible();
});

it('omits the native-owned header while channels are loading', () => {
  mockHostHeader = true;
  mockLoading = true;
  renderPage();
  expect(screen.getByText('Loading')).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Subscription' })).not.toBeInTheDocument();
});
