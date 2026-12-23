/**
 * All and keyword search span every category. A first-page request is never
 * dropped because an earlier one is still in flight.
 *
 * Both list endpoints are F027 cursor waterfalls: the first page asks with a
 * `null` cursor and the answer is `{ list, hasMore, nextCursor }`.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const mockUser = { id: 'tester', role: 'user', is_child_admin: false, is_global_super: false };
const mockGetChatOnlineApi = jest.fn();
const mockGetHomeLabelApi = jest.fn();
const mockGetUncategorized = jest.fn();
const mockRecordUsedAppApi = jest.fn();
const mockIntersections = new Set<() => void>();

jest.mock('~/api/apps', () => ({
  getChatOnlineApi: (...args: unknown[]) => mockGetChatOnlineApi(...args),
  getHomeLabelApi: () => mockGetHomeLabelApi(),
  getUncategorized: (...args: unknown[]) => mockGetUncategorized(...args),
  recordUsedAppApi: (...args: unknown[]) => mockRecordUsedAppApi(...args),
}));

jest.mock('react-router-dom', () => ({
  useLocation: () => ({ pathname: '/square' }),
  useNavigate: () => jest.fn(),
}));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock('~/hooks', () => ({
  useAuthContext: () => ({ user: mockUser }),
  usePrefersMobileLayout: () => false, useLocalize: () => (key: string) => key,
  useFinePointer: () => false,
  useMediaQuery: () => false,
}));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetBsConfig: () => ({ data: undefined }) }));
jest.mock('~/common', () => ({ NotificationSeverity: { SUCCESS: 'success', ERROR: 'error' } }));
jest.mock('~/utils', () => ({
  cn: (...classes: unknown[]) => classes.filter(Boolean).join(' '),
  copyText: jest.fn(),
}));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => null }));
jest.mock('~/components/illustrations', () => ({ EmptyStateIllustration: () => null }));
jest.mock('./appUtils', () => ({ getAppShareUrl: () => '' }));

jest.mock('./components/AgentCard', () => ({
  AgentCard: ({ agent }: { agent: { name: string } }) => <div data-testid="agent">{agent.name}</div>,
}));

jest.mock('./components/MarkLabel', () => ({ __esModule: true, default: () => null }));

jest.mock('./components/AppSearchBar', () => ({
  AppSearchBar: ({ query, onSearch }: { query: string; onSearch: (value: string) => void }) => (
    <input
      data-testid="search-input"
      value={query}
      onChange={(event) => onSearch(event.target.value)}
    />
  ),
}));

import { AgentNavigation } from './components/AgentNavigation';
import { ExplorePlaza } from './explore';

const PAGE_SIZE = 20;

async function selectTaggedTab() {
  fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Finance' }));
  await waitFor(() => expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, '', 7, PAGE_SIZE, 'visible', undefined, true));
}

beforeAll(() => {
  class IntersectionObserverStub {
    private intersect: () => void;
    constructor(callback: IntersectionObserverCallback) {
      this.intersect = () => callback(
        [{ isIntersecting: true } as IntersectionObserverEntry],
        this as unknown as IntersectionObserver,
      );
    }
    observe() {
      mockIntersections.add(this.intersect);
    }
    unobserve() {
      /* no-op */
    }
    disconnect() {
      mockIntersections.delete(this.intersect);
    }
  }
  (globalThis as unknown as { IntersectionObserver: unknown }).IntersectionObserver =
    IntersectionObserverStub;
});

beforeEach(() => {
  mockIntersections.clear();
  mockGetChatOnlineApi.mockResolvedValue({ list: [], hasMore: false, nextCursor: null });
  mockGetHomeLabelApi.mockResolvedValue({ data: [{ id: 7, name: 'Finance' }] });
  mockGetUncategorized.mockResolvedValue({ list: [], hasMore: false, nextCursor: null });
});

async function showLoader() {
  await act(async () => {
    for (const intersect of [...mockIntersections]) intersect();
  });
}

describe('ExplorePlaza search scope', () => {
  it('shows only category tabs alongside search', async () => {
    render(<ExplorePlaza />);
    await screen.findByRole('tab', { name: 'Finance' });
    expect(screen.getByRole('tablist')).toHaveAccessibleName('com_nav_app_center');
    expect(screen.getByTestId('search-input')).toBeInTheDocument();
  });

  it('defaults to All and can return to it from a category', async () => {
    mockGetChatOnlineApi.mockImplementation(async (_cursor, _query, tagId) => ({
      list: tagId === -1
        ? [{ id: '1', name: 'Categorized app' }, { id: '2', name: 'Untagged app' }]
        : [{ id: '1', name: 'Categorized app' }],
      hasMore: false,
      nextCursor: null,
    }));
    render(<ExplorePlaza />);

    await screen.findByText('Untagged app');
    expect(mockGetChatOnlineApi).toHaveBeenNthCalledWith(1, null, '', -1, PAGE_SIZE, 'visible', undefined, true);
    const allTab = screen.getByRole('tab', { name: 'com_app.all', selected: true });
    expect(within(screen.getByRole('tablist', { name: 'com_nav_app_center' })).getAllByRole('tab')[0]).toBe(allTab);

    await selectTaggedTab();
    await waitFor(() => expect(screen.queryByText('Untagged app')).not.toBeInTheDocument());

    fireEvent.keyDown(allTab, { key: 'Enter' });
    await screen.findByText('Untagged app');
    expect(screen.getByText('Categorized app')).toBeInTheDocument();
    expect(mockGetChatOnlineApi).toHaveBeenLastCalledWith(null, '', -1, PAGE_SIZE, 'visible', undefined, true);
    expect(mockGetUncategorized).not.toHaveBeenCalled();
  });

  it('requests touch share permissions on both endpoints', async () => {
    render(<ExplorePlaza />);
    await selectTaggedTab();
    expect(mockGetUncategorized).not.toHaveBeenCalled();

    fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_app_uncategorized' }));
    await waitFor(() => expect(mockGetUncategorized).toHaveBeenCalledWith(null, PAGE_SIZE, undefined, undefined, true));
  });

  it('drops the tag filter while a keyword is present so search spans every tab', async () => {
    render(<ExplorePlaza />);
    await selectTaggedTab();

    fireEvent.change(screen.getByTestId('search-input'), { target: { value: 'expense' } });

    await waitFor(() =>
      expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, 'expense', -1, PAGE_SIZE, 'visible', undefined, true),
    );
    expect(mockGetUncategorized).not.toHaveBeenCalled();
    const categories = screen.getByRole('tablist', { name: 'com_nav_app_center' });
    expect(within(categories).queryByRole('tab', { selected: true })).not.toBeInTheDocument();
  });

  it('searches across tabs from the uncategorized tab too', async () => {
    render(<ExplorePlaza />);

    fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_app_uncategorized' }));
    await waitFor(() => expect(mockGetUncategorized).toHaveBeenCalledWith(null, PAGE_SIZE, undefined, undefined, true));

    fireEvent.change(screen.getByTestId('search-input'), { target: { value: 'expense' } });

    await waitFor(() =>
      expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, 'expense', -1, PAGE_SIZE, 'visible', undefined, true),
    );
  });

  it('clears the keyword when a tab is picked, so the tab shows its own apps', async () => {
    render(<ExplorePlaza />);
    await selectTaggedTab();

    fireEvent.change(screen.getByTestId('search-input'), { target: { value: 'expense' } });
    await waitFor(() =>
      expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, 'expense', -1, PAGE_SIZE, 'visible', undefined, true),
    );

    fireEvent.mouseDown(screen.getByRole('tab', { name: 'com_app_uncategorized' }));

    await waitFor(() => expect(mockGetUncategorized).toHaveBeenCalledWith(null, PAGE_SIZE, undefined, undefined, true));
    expect(screen.getByTestId('search-input')).toHaveValue('');
    expect(screen.getByRole('tab', { name: 'com_app_uncategorized', selected: true })).toBeInTheDocument();
  });

  it('keeps the search result when the previous request resolves late', async () => {
    render(<ExplorePlaza />);
    const financeTab = await screen.findByRole('tab', { name: 'Finance' });

    let resolveFirstPage: (value: { list: unknown[]; hasMore: boolean; nextCursor: string | null }) => void =
      () => undefined;
    mockGetChatOnlineApi.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirstPage = resolve;
        }),
    );
    mockGetChatOnlineApi.mockResolvedValue({
      list: [{ id: '2', name: 'searched app' }],
      hasMore: false,
      nextCursor: null,
    });

    fireEvent.mouseDown(financeTab);
    await waitFor(() => expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, '', 7, PAGE_SIZE, 'visible', undefined, true));

    // Keyword typed while the tab's own page is still in flight.
    fireEvent.change(screen.getByTestId('search-input'), { target: { value: 'expense' } });
    await waitFor(() =>
      expect(mockGetChatOnlineApi).toHaveBeenCalledWith(null, 'expense', -1, PAGE_SIZE, 'visible', undefined, true),
    );
    resolveFirstPage({ list: [{ id: '1', name: 'stale tab app' }], hasMore: false, nextCursor: null });

    await waitFor(() => expect(screen.getAllByTestId('agent')).toHaveLength(1));
    expect(screen.getByTestId('agent')).toHaveTextContent('searched app');
  });
});

it.each([false, true])('pauses scroll after a request fails and retries the same page (append=%s)', async (append) => {
  mockGetChatOnlineApi.mockClear();
  if (append) {
    mockGetChatOnlineApi.mockResolvedValueOnce({
      list: [{ id: '1', name: 'First app' }], hasMore: true, nextCursor: 'next',
    });
  }
  mockGetChatOnlineApi.mockRejectedValueOnce(new Error('unavailable')).mockResolvedValueOnce({
    list: [{ id: '2', name: 'Recovered app' }], hasMore: false, nextCursor: null,
  });
  render(<ExplorePlaza />);
  if (append) {
    await screen.findByText('First app');
    await showLoader();
  }

  const retry = await screen.findByRole('button', { name: 'com_ui_retry' });
  await showLoader();
  expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(append ? 2 : 1);
  if (append) expect(screen.getByText('First app')).toBeTruthy();

  fireEvent.click(retry);
  await screen.findByText('Recovered app');
  expect(mockGetChatOnlineApi).toHaveBeenLastCalledWith(append ? 'next' : null, '', -1, PAGE_SIZE, 'visible', undefined, true);
});

describe('ExplorePlaza failed pages', () => {
  beforeEach(() => {
    jest.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  it('stops automatic requests after 25008 and retries only when asked', async () => {
    mockGetChatOnlineApi.mockRejectedValue(Object.assign(new Error('Projection unavailable'), { status_code: 25008 }));
    render(<ExplorePlaza />);
    await screen.findByRole('alert');
    expect(screen.queryByText('com_app_explore_no_agents')).not.toBeInTheDocument();
    expect(screen.queryByText('com_app_explore_loading_more')).not.toBeInTheDocument();
    for (let n = 0; n < 3; n++) await showLoader();
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(1);

    mockGetChatOnlineApi.mockResolvedValue({ list: [{ id: 'own', name: 'Own app' }], hasMore: false, nextCursor: null });
    fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
    await screen.findByText('Own app');
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps existing cards and retries the same cursor after an append fails', async () => {
    mockGetChatOnlineApi.mockResolvedValueOnce({
      list: [{ id: '1', name: 'First app' }], hasMore: true, nextCursor: 'page-2',
    }).mockRejectedValue(new Error('Network unavailable'));
    render(<ExplorePlaza />);
    await screen.findByText('First app');
    await showLoader();
    await screen.findByRole('alert');
    expect(screen.getByText('First app')).toBeInTheDocument();
    for (let n = 0; n < 3; n++) await showLoader();
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(2);

    mockGetChatOnlineApi.mockResolvedValue({
      list: [{ id: '2', name: 'Second app' }], hasMore: false, nextCursor: null,
    });
    fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
    await screen.findByText('Second app');
    expect(screen.getAllByTestId('agent')).toHaveLength(2);
    expect(mockGetChatOnlineApi).toHaveBeenLastCalledWith('page-2', '', -1, PAGE_SIZE, 'visible', undefined, true);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('allows changing category after the first page fails', async () => {
    mockGetChatOnlineApi.mockRejectedValueOnce(new Error('Unavailable')).mockResolvedValue({
      list: [{ id: '2', name: 'Finance app' }], hasMore: false, nextCursor: null,
    });
    render(<ExplorePlaza />);
    await screen.findByRole('alert');
    await selectTaggedTab();
    await screen.findByText('Finance app');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    { list: [], hasMore: true, nextCursor: 'page-2' },
    { list: [{ id: '1', name: 'App' }], hasMore: true, nextCursor: null },
  ])('stops when the response cannot advance pagination: %j', async (response) => {
    mockGetChatOnlineApi.mockResolvedValue(response);
    render(<ExplorePlaza />);
    await screen.findByRole('alert');
    await showLoader();
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(1);
  });

  it('stops when an append returns its input cursor', async () => {
    mockGetChatOnlineApi.mockResolvedValue({
      list: [{ id: '1', name: 'First app' }], hasMore: true, nextCursor: 'page-2',
    });
    render(<ExplorePlaza />);
    await screen.findByText('First app');
    await showLoader();
    await screen.findByRole('alert');
    await showLoader();
    expect(screen.getAllByTestId('agent')).toHaveLength(1);
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(2);
  });

  it('does not replace a newer search with an old request failure', async () => {
    let rejectFirst: (reason: Error) => void = () => undefined;
    mockGetChatOnlineApi.mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject; }));
    render(<ExplorePlaza />);
    await waitFor(() => expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(1));
    mockGetChatOnlineApi.mockResolvedValue({
      list: [{ id: '2', name: 'Search result' }], hasMore: false, nextCursor: null,
    });
    fireEvent.change(screen.getByTestId('search-input'), { target: { value: 'search' } });
    await screen.findByText('Search result');
    await act(async () => { rejectFirst(new Error('Old request failed')); });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Search result')).toBeInTheDocument();
  });

  it('keeps the current append locked when a previous filter finishes late', async () => {
    type Page = { list: { id: string; name: string }[]; hasMore: boolean; nextCursor: string | null };
    let resolveOld: (page: Page) => void = () => undefined;
    let resolveCurrent: (page: Page) => void = () => undefined;
    mockGetChatOnlineApi
      .mockResolvedValueOnce({ list: [{ id: '1', name: 'Old result' }], hasMore: true, nextCursor: 'old-page' })
      .mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
      .mockResolvedValueOnce({ list: [{ id: '2', name: 'New result' }], hasMore: true, nextCursor: 'new-page' })
      .mockImplementationOnce(() => new Promise((resolve) => { resolveCurrent = resolve; }));
    render(<ExplorePlaza />);
    await screen.findByText('Old result');
    await showLoader();
    await selectTaggedTab();
    await screen.findByText('New result');
    await showLoader();
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(4);
    expect(mockGetChatOnlineApi).toHaveBeenNthCalledWith(3, null, '', 7, PAGE_SIZE, 'visible', undefined, true);
    expect(mockGetChatOnlineApi).toHaveBeenNthCalledWith(4, 'new-page', '', 7, PAGE_SIZE, 'visible', undefined, true);
    await act(async () => {
      resolveOld({ list: [{ id: '3', name: 'Stale append' }], hasMore: false, nextCursor: null });
    });
    // Tail row is a muted 16px ring (组件-Loading加载.md §2.2) — the brand
    // colour must not leak in from an ancestor class.
    const loadingLabel = screen.getByText('com_app_explore_loading_more');
    expect(loadingLabel).toHaveClass('text-text-3');
    expect(loadingLabel.parentElement).not.toHaveClass('text-blue-500');
    await showLoader();
    expect(mockGetChatOnlineApi).toHaveBeenCalledTimes(4);
    await act(async () => {
      resolveCurrent({ list: [{ id: '4', name: 'Current append' }], hasMore: false, nextCursor: null });
    });
    expect(screen.getByText('Current append')).toBeInTheDocument();
    expect(screen.queryByText('Stale append')).not.toBeInTheDocument();
  });
});

it.each([
  ['admin', false, false, true],
  ['user', true, false, true],
  ['user', false, true, true],
  ['user', false, false, false],
] as const)('gates tag settings for %s child=%s global=%s', async (role, child, globalAdmin, allowed) => {
  Object.assign(mockUser, { role, is_child_admin: child, is_global_super: globalAdmin });
  render(<ExplorePlaza />);
  await screen.findByRole('tab', { name: 'Finance' });
  expect(Boolean(screen.queryByRole('button', { name: 'com_label_settings_title' }))).toBe(allowed);
});

it('shows square categories without settings by default even for admins', async () => {
  mockUser.role = 'admin';
  render(<AgentNavigation activeCategory="all" onCategoryChange={jest.fn()} />);
  await screen.findByRole('tab', { name: 'Finance' });
  expect(screen.queryByRole('button', { name: 'com_label_settings_title' })).toBeNull();
});
