import type { ReactNode } from 'react';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ContextWrapper from '@/contexts';
import App from '@/App';
import { getUserInfo } from '@/controllers/API/user';

interface ChildrenProps { children?: ReactNode; }

// Exercise the actual application shell and UserProvider; only peripheral UI,
// backend responses and unrelated routes are replaced.
vi.mock('@/controllers/API/user', () => ({ getUserInfo: vi.fn(), logoutApi: vi.fn() }));
vi.mock('@/controllers/API', () => ({
  delComponentApi: vi.fn(), getComponents: vi.fn(), overridComponent: vi.fn(), saveComponent: vi.fn(),
}));
vi.mock('@/controllers/request', () => ({
  requestInterceptor: {}, captureAndAlertRequestErrorHoc: (value: unknown) => value,
}));
vi.mock('@/routes', async () => {
  const { createMemoryRouter } = await import('react-router-dom');
  const { default: McpAuthorized } = await import('@/pages/McpAuthorized');
  const router = () => createMemoryRouter([
    { path: '/mcp-authorized', element: <McpAuthorized /> },
    { path: '*', element: <div data-testid="platform-shell" /> },
  ], { initialEntries: [window.location.pathname + window.location.search] });
  return { getAdminRouter: router, getPrivateRouter: router, publicRouter: router(),
    resolveRoutePermissions: () => [], resolveAdminLandingPath: () => '/label' };
});
vi.mock('@/contexts/alertContext', async () => {
  const { createContext } = await import('react');
  return { AlertProvider: ({ children }: ChildrenProps) => children, alertContext: createContext({}) };
});
vi.mock('@/contexts/locationContext', async () => {
  const { createContext } = await import('react');
  return { LocationProvider: ({ children }: ChildrenProps) => children, locationContext: createContext({
    setCurrent: vi.fn(), setShowSideBar: vi.fn(), setIsStackedOpen: vi.fn(),
  }) };
});
vi.mock('@xyflow/react', () => ({ ReactFlowProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/components/bs-ui/tooltip', () => ({ TooltipProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/SSEContext', () => ({ SSEProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/darkContext', () => ({ DarkProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/popUpContext', () => ({ default: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/tabsContext', () => ({ TabsProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/typesContext', () => ({ TypesProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/contexts/undoRedoContext', () => ({ UndoRedoProvider: ({ children }: ChildrenProps) => children }));
vi.mock('@/alerts/error', () => ({ default: () => null }));
vi.mock('@/alerts/notice', () => ({ default: () => null }));
vi.mock('@/alerts/success', () => ({ default: () => null }));
vi.mock('@/components/bs-ui/toast', () => ({ Toaster: () => null }));
vi.mock('@/components/bs-ui/toast/use-toast', () => ({ useToast: () => ({ toast: vi.fn() }), toast: vi.fn() }));
vi.mock('@/components/bs-icons/loading', () => ({ LoadingIcon: () => null }));
vi.mock('i18next', () => ({ default: { changeLanguage: vi.fn() } }));

describe('MCP callback through the full platform entry', () => {
  const original = window.location;
  let replace: ReturnType<typeof vi.fn>;
  let navigate: ReturnType<typeof vi.fn>;
  const ordinary = { user_id: 101, role: 'user', has_admin_console: false, has_workbench: true };
  const admin = { user_id: 102, role: 'admin', has_admin_console: true, has_workbench: true };

  function open(path: string) {
    const url = new URL(path, 'http://localhost:3000');
    replace = vi.fn(); navigate = vi.fn();
    let href = url.href;
    Object.defineProperty(window, 'location', { configurable: true, value: {
      origin: url.origin, pathname: url.pathname, search: url.search, replace,
      get href() { return href; }, set href(value: string) { navigate(value); href = value; },
    } });
  }

  beforeEach(() => { vi.useFakeTimers(); vi.clearAllMocks(); localStorage.clear(); });
  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(window, 'location', { configurable: true, value: original });
    (globalThis as { __APP_ENV__?: unknown }).__APP_ENV__ = { BASE_URL: '' };
  });

  it.each([ordinary, admin])('does not let account $role or login-return redirects steal the callback', async (user) => {
    const callback = 'qwenwork-cn://mcp-oauth?code=synthetic&state=s%2B1';
    open('/mcp-authorized?callback=' + encodeURIComponent(callback));
    vi.mocked(getUserInfo).mockResolvedValue(user as never);
    localStorage.setItem('LOGIN_PATHNAME', window.location.origin + '/workspace/');
    localStorage.setItem('LOGIN_PATHNAME_AT', String(Date.now()));
    await act(async () => { render(<ContextWrapper><App /></ContextWrapper>); });
    expect(screen.getByRole('link').getAttribute('href')).toBe(callback);
    expect(getUserInfo).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(localStorage.getItem('LOGIN_PATHNAME')).not.toBeNull();
    act(() => vi.advanceTimersByTime(300));
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
  });

  it.each([ordinary, admin])('rejects malicious callbacks independently of account $role', async (user) => {
    open('/mcp-authorized?callback=' + encodeURIComponent('https://evil.example/cb'));
    vi.mocked(getUserInfo).mockResolvedValue(user as never);
    await act(async () => { render(<ContextWrapper><App /></ContextWrapper>); });
    act(() => vi.advanceTimersByTime(10000));
    expect(screen.queryByRole('link')).toBeNull();
    expect(getUserInfo).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
  });

  it('honors the configured application base without authenticating the handoff page', async () => {
    (globalThis as { __APP_ENV__?: unknown }).__APP_ENV__ = { BASE_URL: '/platform' };
    const callback = 'http://localhost:50241/cb?code=synthetic&state=s1';
    open('/platform/mcp-authorized/?callback=' + encodeURIComponent(callback));
    await act(async () => { render(<ContextWrapper><App /></ContextWrapper>); });
    expect(screen.getByRole('link').getAttribute('href')).toBe(callback);
    expect(getUserInfo).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(300));
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
  });

  it('keeps the workbench permission redirect for ordinary platform pages', async () => {
    open('/label');
    vi.mocked(getUserInfo).mockResolvedValue(ordinary as never);
    await act(async () => { render(<ContextWrapper><App /></ContextWrapper>); });
    expect(getUserInfo).toHaveBeenCalledTimes(1);
    expect(replace).toHaveBeenCalledTimes(1);
    expect(replace.mock.calls[0][0]).toContain('/workspace/');
  });
});
