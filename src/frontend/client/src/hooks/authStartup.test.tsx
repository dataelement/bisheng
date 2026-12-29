import { StartupLoading } from '~/components/ui/icon/Loading/StartupLoading';
import { act, render, screen, waitFor, cleanup, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import type { ComponentType, PropsWithChildren } from 'react';
// Exercise the existing state model with its real test provider.
const { RecoilRoot } = jest.requireActual<{ RecoilRoot: ComponentType<PropsWithChildren> }>('recoil');
import { MemoryRouter, useLocation } from 'react-router-dom';
import type { AuthEvent, AuthSessionMetadata } from '@bisheng/api-client';
import { AuthContextProvider, useAuthContext } from './AuthContext';

let mockHostPending = false;
let mockSnapshot: AuthSessionMetadata | null = null;
let mockLogoutOptions: { onError?: (error: Error) => void } | undefined;
const browserSession: AuthSessionMetadata = {
  session_id: 'a'.repeat(32), refresh_mode: 'cookie', delivery_state: 'BOUND',
  access_expires_at: '2027-01-01T00:00:00Z', session_expires_at: '2027-02-01T00:00:00Z', refresh_expires_at: null,
};
const mockTranslate = (key: string) => key;
let mockSubscription: ((event?: AuthEvent) => void) | undefined;
const mockInitialize = jest.fn();
const mockGetUser = jest.fn();
const mockGetConfig = jest.fn().mockResolvedValue({});
const mockMutateLogout = jest.fn();
const mockRefresh = jest.fn().mockResolvedValue(false);
jest.mock('~/api/request', () => ({ platformAuth: {
  initialize: (...args: unknown[]) => mockInitialize(...args), refresh: (...args: unknown[]) => mockRefresh(...args),
  get snapshot() { return mockSnapshot; }, get hostPending() { return mockHostPending; }, subscribe: (listener: (event?: AuthEvent) => void) => { mockSubscription = listener; return () => {}; },
} }));
jest.mock('~/types/chat', () => ({ setTokenHeader: jest.fn() }));
jest.mock('~/store', () => ({ __esModule: true, default: jest.requireActual('~/store/user').default }));
jest.mock('~/hooks/queries/data-provider', () => ({
  useGetBsConfig: () => jest.requireActual('@tanstack/react-query').useQuery(['bishengConfig'], () => mockGetConfig(), { retry: false }),
  useLogoutUserMutation: (options: typeof mockLogoutOptions) => { mockLogoutOptions = options; return { mutate: mockMutateLogout }; },
  useGetUserQuery: (config: { enabled: boolean }) => jest.requireActual('@tanstack/react-query').useQuery(['user'], () => mockGetUser(), { enabled: config.enabled, retry: false }),
}));
jest.mock('react-i18next', () => ({ useTranslation: () => ({ t: mockTranslate }) }));
jest.mock('@bisheng/api-client', () => ({ requestHostAuthRenewal: jest.fn() }));
jest.mock('~/utils/platformAdminUrl', () => ({ getPlatformAdminPanelUrl: () => '/admin' }));
jest.mock('~/components/ui/icon/Loading', () => ({ LoadingIcon: () => <span>Signing out</span> }));
const profile = (name: string) => ({ id: name, _id: name, name, role: 'USER' });
function Child() {
  const context = useAuthContext();
  const location = useLocation();
  return <><button onClick={context.logout}>Sign out</button><p data-loading={String(context.isUserLoading)} data-path={location.pathname}>{context.user?.name ?? 'anonymous'}|{String(context.isAuthenticated)}</p></>;
}
function ConfigConsumer() {
  useQuery(['workbench-config'], () => mockGetConfig(), { retry: false });
  return <span>Protected workspace</span>;
}
function mount(withConfig = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } }, logger: { log: () => {}, warn: console.warn, error: () => {} } });
  render(<QueryClientProvider client={client}><RecoilRoot><MemoryRouter>
    <AuthContextProvider authConfig={{ test: true, loginRedirect: '' }}><Child />{withConfig && <ConfigConsumer />}</AuthContextProvider>
  </MemoryRouter></RecoilRoot></QueryClientProvider>);
  return client;
}
beforeEach(() => { mockHostPending = false; mockSnapshot = browserSession; mockLogoutOptions = undefined; mockSubscription = undefined; mockInitialize.mockReset(); mockInitialize.mockImplementation(async () => mockSnapshot); mockGetUser.mockReset(); mockGetUser.mockResolvedValue(profile('Alice')); mockGetConfig.mockClear(); mockMutateLogout.mockReset(); });
afterEach(cleanup);
it('waits for shared initialization before the identity query or route consumers mount', async () => {
  let finish: ((value: AuthSessionMetadata) => void) | undefined;
  mockInitialize.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  mount();
  expect(mockGetUser).not.toHaveBeenCalled();
  expect(screen.queryByText('anonymous|false')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveAttribute('aria-busy', 'true');
  expect(screen.queryByText('platformAuth.loading')).not.toBeInTheDocument();
  await act(async () => { finish?.(browserSession); });
  await screen.findByText('Alice|true');
});
it('clears old identity and cached business data on cross-tab logout', async () => {
  const client = mount();
  await screen.findByText('Alice|true');
  client.setQueryData(['old-account-business'], { private: true });
  const calls = mockGetUser.mock.calls.length;
  mockSnapshot = null;
  await act(async () => { mockSubscription?.({ type: 'logout', session: 'a'.repeat(32) }); });
  await screen.findByText('anonymous|false');
  expect(client.getQueryData(['old-account-business'])).toBeUndefined();
  expect(mockGetUser).toHaveBeenCalledTimes(calls);
});
it('does not restart protected configuration while local logout waits for remote revocation', async () => {
  mockMutateLogout.mockImplementation(() => {
    mockSnapshot = null;
    mockSubscription?.({ type: 'logout', session: browserSession.session_id });
  });
  mount(true);
  await screen.findByText('Alice|true');
  const calls = mockGetConfig.mock.calls.length;
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Sign out' })); });
  expect(screen.queryByText('Protected workspace')).not.toBeInTheDocument();
  expect(mockMutateLogout).toHaveBeenCalledTimes(1);
  expect(mockGetConfig).toHaveBeenCalledTimes(calls);
});
it('fetches the new account after cross-tab login and fences late old query results', async () => {
  let oldFinish: ((value: ReturnType<typeof profile>) => void) | undefined;
  mockGetUser.mockImplementationOnce(() => new Promise(resolve => { oldFinish = resolve; }))
    .mockResolvedValue(profile('Bob'));
  const client = mount();
  await waitFor(() => expect(oldFinish).toBeDefined());
  client.setQueryData(['old-account-business'], { private: true });
  await act(async () => { mockSubscription?.({ type: 'login', session: 'b'.repeat(32) }); });
  await screen.findByText('Bob|true');
  await act(async () => { oldFinish?.(profile('Alice')); });
  expect(screen.queryByText('Alice|true')).not.toBeInTheDocument();
  expect(client.getQueryData(['old-account-business'])).toBeUndefined();
});
it('ignores late tokenUpdated events after logout', async () => {
  mount();
  await screen.findByText('Alice|true');
  mockSnapshot = null;
  await act(async () => { mockSubscription?.({ type: 'logout', session: 'a'.repeat(32) }); });
  await screen.findByText('anonymous|false');
  const calls = mockInitialize.mock.calls.length;
  await act(async () => { window.dispatchEvent(new CustomEvent('tokenUpdated', { detail: 'old-token' })); });
  expect(mockInitialize).toHaveBeenCalledTimes(calls);
  expect(screen.getByText('anonymous|false')).toBeInTheDocument();
});

it('does not query identity or mount routes while the mobile host restores a cold WebView', async () => {
  mockHostPending = true;
  mockSnapshot = null;
  mockInitialize.mockResolvedValue(null);
  mount();
  await screen.findByText('platformAuth.hostReconnect');
  expect(mockGetUser).not.toHaveBeenCalled();
  expect(screen.queryByText('anonymous|false')).not.toBeInTheDocument();
});

const hostSession: AuthSessionMetadata = {
  session_id: 'a'.repeat(32), refresh_mode: 'host', delivery_state: 'BOUND',
  access_expires_at: '2027-01-01T00:00:00Z', session_expires_at: '2027-02-01T00:00:00Z', refresh_expires_at: null,
};

it('resumes identity and routes after the host replaces an expired cold WebView credential', async () => {
  mockHostPending = true;
  mockSnapshot = null;
  mockInitialize.mockImplementation(async (force?: boolean) => {
    if (!force) return null;
    mockHostPending = false;
    mockSnapshot = hostSession;
    return hostSession;
  });
  mount();
  await screen.findByText('platformAuth.hostReconnect');
  expect(mockGetUser).not.toHaveBeenCalled();
  await act(async () => { window.dispatchEvent(new CustomEvent('tokenUpdated')); });
  await screen.findByText('Alice|true');
  expect(mockInitialize).toHaveBeenCalledWith(true);
  expect(screen.queryByText('platformAuth.hostReconnect')).not.toBeInTheDocument();
});

it('keeps a pending host connection retryable after a temporary renewal failure', async () => {
  mockHostPending = true;
  mockSnapshot = null;
  mockInitialize.mockImplementation(async (force?: boolean) => {
    if (force) throw new Error('network unavailable');
    return null;
  });
  mount();
  await screen.findByText('platformAuth.hostReconnect');
  await act(async () => { window.dispatchEvent(new CustomEvent('tokenUpdated')); });
  expect(screen.getByText('platformAuth.hostReconnect')).toBeInTheDocument();
  expect(mockHostPending).toBe(true);
  expect(mockGetUser).not.toHaveBeenCalled();
});

it('does not restore a host identity when logout wins an in-flight renewal', async () => {
  mockHostPending = true;
  mockSnapshot = null;
  let finish: ((session: null) => void) | undefined;
  mockInitialize.mockImplementation((force?: boolean) => force
    ? new Promise(resolve => { finish = resolve; }) : Promise.resolve(null));
  mount();
  await screen.findByText('platformAuth.hostReconnect');
  await act(async () => { window.dispatchEvent(new CustomEvent('tokenUpdated')); });
  expect(finish).toBeDefined();
  mockGetUser.mockRejectedValue(new Error('signed out'));
  mockHostPending = false;
  await act(async () => { mockSubscription?.({ type: 'logout', session: hostSession.session_id }); });
  await screen.findByText('anonymous|false');
  // The shared controller fences an initialization that lost to logout with null.
  await act(async () => { finish?.(null); });
  expect(screen.getByText('anonymous|false')).toBeInTheDocument();
});

it('stays anonymous after a rejected session even when the legacy user endpoint would succeed', async () => {
  mockSnapshot = null;
  mockInitialize.mockResolvedValue(null);
  mount();
  const status = await screen.findByText('anonymous|false');
  expect(status).toHaveAttribute('data-loading', 'false');
  expect(mockGetUser).not.toHaveBeenCalled();
});

it('leaves the account page when remote logout fails before environment settings load', async () => {
  mount();
  await screen.findByText('Alice|true');
  mockSnapshot = null;
  await act(async () => {
    mockSubscription?.({ type: 'logout', session: browserSession.session_id });
    mockLogoutOptions?.onError?.(new Error('offline'));
  });
  const status = await screen.findByText('anonymous|false');
  expect(status).toHaveAttribute('data-path', '/admin');
  expect(status).toHaveAttribute('data-loading', 'false');
});

it('keeps the original startup layer active across consecutive auth fallbacks', async () => {
  const layer = document.createElement('div');
  layer.id = 'brand-startup-layer';
  document.body.appendChild(layer);
  try {
    const { rerender, unmount } = render(<StartupLoading key="session" />);
    expect(layer).toHaveAttribute('data-active');
    rerender(<StartupLoading key="user" />);
    expect(document.getElementById(layer.id)).toBe(layer);
    expect(layer).toHaveAttribute('data-active');
    expect(screen.getByRole('status')).toBeEmptyDOMElement();
    unmount();
    await Promise.resolve();
    expect(layer).not.toHaveAttribute('data-active');
  } finally {
    layer.remove();
  }
});

it('keeps the page when a background identity check fails in the desktop app', async () => {
  mockSnapshot = hostSession;
  const client = mount();
  const status = await screen.findByText('Alice|true');
  mockGetUser.mockRejectedValue(new Error('network'));
  await act(async () => { await client.refetchQueries(['user']); });
  expect(client.getQueryState(['user'])?.status).toBe('error');
  expect(status).toHaveAttribute('data-loading', 'false');
  expect(screen.getByText('Alice|true')).toBeInTheDocument();
});

it('still reports loading when the first identity check fails in the desktop app', async () => {
  mockSnapshot = hostSession;
  mockGetUser.mockRejectedValue(new Error('network'));
  const client = mount();
  await waitFor(() => expect(client.getQueryState(['user'])?.status).toBe('error'));
  expect(screen.getByText('anonymous|false')).toHaveAttribute('data-loading', 'true');
});
