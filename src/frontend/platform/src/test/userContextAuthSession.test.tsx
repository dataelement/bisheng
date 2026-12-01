import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useContext } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { AuthSessionMetadata } from '@bisheng/api-client';
import { UserProvider, userContext } from '@/contexts/userContext';
import { useAuthSessionStore } from '@/store/authSessionStore';

const mocks = vi.hoisted(() => ({ initialize: vi.fn(), getUserInfo: vi.fn() }));
vi.mock('@bisheng/api-client', () => ({ requestHostAuthRenewal: vi.fn() }));
vi.mock('@bisheng/ui', () => ({ notification: { open: vi.fn() } }));
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: vi.fn() }));
vi.mock('@/routes', () => ({ resolveAdminLandingPath: () => '/dashboard', resolveRoutePermissions: () => ['board'] }));
vi.mock('@/utils/loginReturnTo', () => ({ hasDesktopLoginReturnTo: () => false, hasOAuthConsentLoginReturnTo: () => false, isOAuthConsentPath: () => false }));
vi.mock('@/hooks/useCurrentIdentityRefresh', () => ({ useCurrentIdentityRefresh: vi.fn() }));
vi.mock('@/controllers/API', () => ({ delComponentApi: vi.fn(), getComponents: vi.fn(), overridComponent: vi.fn(), saveComponent: vi.fn() }));
vi.mock('@/controllers/API/user', () => ({ getUserInfo: () => mocks.getUserInfo(), logoutApi: vi.fn() }));
vi.mock('@/controllers/request', () => ({
  platformAuth: { initialize: () => mocks.initialize(), hostPending: false, subscribe: () => () => {} },
  markSessionKickAck: vi.fn(), requestInterceptor: {},
}));

function Identity() {
  const { user } = useContext(userContext);
  return <p>{user?.user_name ?? 'anonymous'}</p>;
}
function mount() {
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><UserProvider><Identity /></UserProvider></QueryClientProvider>);
}
beforeEach(() => {
  vi.stubGlobal('BASE_URL', '');
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
    removeItem: (key: string) => { values.delete(key); },
  });
  useAuthSessionStore.setState({ phase: 'loading', session: null });
  mocks.initialize.mockReset();
  mocks.getUserInfo.mockReset().mockResolvedValue({ user_id: 7, user_name: 'Alice', role: 'admin' });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('does not restore a legacy identity after the session endpoint rejected it', async () => {
  mocks.initialize.mockResolvedValue(null);
  mount();
  await screen.findByText('anonymous');
  expect(mocks.getUserInfo).not.toHaveBeenCalled();
  expect(useAuthSessionStore.getState().session).toBeNull();
});

it('loads identity after a valid session is restored', async () => {
  const session: AuthSessionMetadata = {
    session_id: 'a'.repeat(32), refresh_mode: 'cookie', delivery_state: 'BOUND',
    access_expires_at: '2027-01-01T00:00:00Z', session_expires_at: '2027-02-01T00:00:00Z', refresh_expires_at: null,
  };
  mocks.initialize.mockResolvedValue(session);
  mount();
  await waitFor(() => expect(mocks.getUserInfo).toHaveBeenCalledOnce());
  await screen.findByText('Alice');
});
