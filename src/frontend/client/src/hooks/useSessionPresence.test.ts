import { act, renderHook, waitFor } from '@testing-library/react';

jest.mock('axios', () => {
  const actual = jest.requireActual<typeof import('axios')>('axios');
  const instance = actual.create();
  return { __esModule: true, ...actual, default: { ...actual, create: () => instance } };
});
jest.mock('react-activation', () => ({ useActivate: jest.fn(), useUnactivate: jest.fn() }));
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
  useToast: () => ({ showToast: jest.fn() }),
}));
jest.mock('~/utils', () => ({ generateUUID: () => 'page-lease' }));
jest.mock('~/utils/loginRedirect', () => ({ redirectToLogin: jest.fn() }));

const previousAppBase = __APP_ENV__.BASE_URL;
Object.assign(__APP_ENV__, { BASE_URL: '/workspace' });
const { useSessionPresence } = jest.requireActual<typeof import('./useSessionPresence')>('./useSessionPresence');
const transport = (jest.requireMock('axios') as typeof import('axios')).default.create();
const previousAdapter = transport.defaults.adapter;
const previousTransportBase = transport.defaults.baseURL;
const previousBeacon = Object.getOwnPropertyDescriptor(navigator, 'sendBeacon');
const urls: string[] = [];
const sendBeacon = jest.fn(() => true);

beforeEach(() => {
  jest.useFakeTimers();
  urls.length = 0;
  Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: sendBeacon });
  transport.defaults.adapter = async config => {
    if (config.url?.includes('/department-flow/presence/')) urls.push(transport.getUri(config));
    return {
      config, status: 200, statusText: 'OK', headers: {},
      data: { status_code: 200, data: { outcome: 'held', department_id: 7, scope_tenant_id: 7, source: 'own' } },
    };
  };
});

afterEach(() => {
  jest.useRealTimers();
  transport.defaults.adapter = previousAdapter;
  transport.defaults.baseURL = previousTransportBase;
  if (previousBeacon) Object.defineProperty(navigator, 'sendBeacon', previousBeacon);
  else Reflect.deleteProperty(navigator, 'sendBeacon');
});

afterAll(() => { Object.assign(__APP_ENV__, { BASE_URL: previousAppBase }); });

it.each(['/workspace', '/workspace/'])('uses one workspace prefix for leases and unload with base %s', async base => {
  transport.defaults.baseURL = base;
  const { unmount } = renderHook(() => useSessionPresence('conversation'));
  await waitFor(() => expect(urls).toEqual(['/workspace/api/v1/department-flow/presence/ensure']));

  await act(async () => { jest.advanceTimersByTime(30_000); });
  await waitFor(() => expect(urls).toHaveLength(2));
  expect(urls[1]).toBe('/workspace/api/v1/department-flow/presence/ensure');

  act(() => { window.dispatchEvent(new Event('pagehide')); });
  expect(sendBeacon).toHaveBeenCalledWith('/workspace/api/v1/department-flow/presence/release', expect.any(Blob));

  await act(async () => { unmount(); });
  await waitFor(() => expect(urls[2]).toBe('/workspace/api/v1/department-flow/presence/release'));
});
