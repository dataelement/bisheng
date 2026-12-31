import { act, render, renderHook, screen } from '@testing-library/react';
import { useEffect, type PropsWithChildren, type ComponentType } from 'react';
import * as client from '~/utils/clientEnvironment';
import { openExternalApp } from '../appUtils';
import { getFrequently, pinAppApi, recordUsedAppApi } from '~/api/apps';
import type { AppItem } from '~/@types/app';
import { useAppCenter } from './useAppCenter';

// Exercise the existing store with its real provider; the product state model stays unchanged.
const { RecoilRoot } = jest.requireActual<{ RecoilRoot: ComponentType<PropsWithChildren> }>('recoil');
const mockShowToast = jest.fn();
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn(), useLocation: () => ({ pathname: '/apps' }) }));
jest.mock('~/api/apps', () => ({ getFrequently: jest.fn(), pinAppApi: jest.fn(), recordUsedAppApi: jest.fn(async () => undefined) }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));
jest.mock('~/hooks', () => ({ usePrefersMobileLayout: () => false, useLocalize: () => (key: string) => key }));
jest.mock('~/utils/convos', () => ({ dateKeys: {} }));
jest.mock('~/utils', () => ({ copyText: jest.fn(), generateUUID: jest.fn() }));
jest.mock('~/common', () => ({ NotificationSeverity: { INFO: 'info', WARNING: 'warning', SUCCESS: 'success' } }));

const app: AppItem = { id: 'asst-1', name: 'Assistant', description: '', logo: '', user_id: '7', flow_type: 5, is_pinned: false };
const mockList = jest.mocked(getFrequently);
const mockPin = jest.mocked(pinAppApi);

beforeEach(() => {
  mockPin.mockReset();
  mockList.mockReset();
  mockList.mockResolvedValue({ status_code: 200, data: { list: [app], total: 1 } });
});

function RecentApps() {
  const { apps, fetchApps } = useAppCenter();
  useEffect(() => { void fetchApps(); }, [fetchApps]);
  return <div>{apps.map((item) => <span key={item.id}>{item.name}</span>)}</div>;
}

it('keeps the new list when an earlier tab mount finishes loading late', async () => {
  const previous = { ...app, name: 'Previous list' };
  let resolvePrevious: (value: { data: { list: AppItem[]; total: number } }) => void = () => {};
  mockList
    .mockImplementationOnce(() => new Promise(resolve => { resolvePrevious = resolve; }))
    .mockResolvedValueOnce({ data: { list: [app], total: 1 } });

  const { rerender } = render(<RecoilRoot><RecentApps key="first" /></RecoilRoot>);
  rerender(<RecoilRoot><RecentApps key="second" /></RecoilRoot>);
  expect(await screen.findByText(app.name)).toBeInTheDocument();

  await act(async () => { resolvePrevious({ data: { list: [previous], total: 1 } }); });
  expect(screen.getByText(app.name)).toBeInTheDocument();
  expect(screen.queryByText(previous.name)).not.toBeInTheDocument();
});

it('reads persisted pin state after pin, reload and unpin', async () => {
  let pinned = false;
  mockPin.mockImplementation(async (_id, value) => { pinned = value; return { status_code: 200 }; });
  mockList.mockImplementation(async () => ({ status_code: 200, data: { list: [{ ...app, is_pinned: pinned }], total: 1 } }));
  const view = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await view.result.current.fetchApps(); });
  await act(async () => { await view.result.current.togglePin(view.result.current.apps[0]); });
  expect(view.result.current.apps[0].is_pinned).toBe(true);
  view.unmount();
  const reloaded = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await reloaded.result.current.fetchApps(); });
  expect(reloaded.result.current.apps[0].is_pinned).toBe(true);
  await act(async () => { await reloaded.result.current.togglePin(reloaded.result.current.apps[0]); });
  expect(reloaded.result.current.apps[0].is_pinned).toBe(false);
  expect(mockPin.mock.calls).toEqual([['asst-1', true], ['asst-1', false]]);
  expect(mockShowToast).toHaveBeenCalledTimes(0);
});

it.each([false, true])('reports business failure and preserves pinned=%s', async (pinned) => {
  const current = { ...app, is_pinned: pinned };
  mockList.mockResolvedValue({ status_code: 200, data: { list: [current], total: 1 } });
  mockPin.mockResolvedValue({ status_code: 12015, status_message: 'App unavailable' });
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  await act(async () => { await result.current.togglePin(result.current.apps[0]); });
  expect(result.current.apps[0].is_pinned).toBe(pinned);
  expect(mockList).toHaveBeenCalledTimes(1);
  expect(mockShowToast).toHaveBeenCalledWith({ message: pinned ? 'com_app_unpin_failed' : 'com_app_pin_failed', severity: 'warning' });
});

it('reports a network failure and keeps the current list', async () => {
  mockPin.mockRejectedValue(new Error('Network error'));
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  await act(async () => { await result.current.togglePin(result.current.apps[0]); });
  expect(result.current.apps).toEqual([app]);
  expect(mockList).toHaveBeenCalledTimes(1);
  expect(mockShowToast).toHaveBeenCalledWith({ message: 'com_app_pin_failed', severity: 'warning' });
});

it('asks the server for one kind and restarts from the first page (F001)', async () => {
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  expect(mockList).toHaveBeenLastCalledWith(1, 20, undefined);
  await act(async () => { result.current.setTypeFilter('hosted'); });
  expect(result.current.typeFilter).toBe('hosted');
  expect(mockList).toHaveBeenLastCalledWith(1, 20, 35);
  await act(async () => { result.current.setTypeFilter('hosted'); });
  expect(mockList).toHaveBeenCalledTimes(2);
  await act(async () => { result.current.setTypeFilter('all'); });
  expect(mockList).toHaveBeenLastCalledWith(1, 20, undefined);
});

it('keeps center launches separate from sidebar workspace routes', () => {
  const open = jest.spyOn(window, 'open').mockImplementation(() => null);
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  act(() => {
    result.current.continueChat({ ...app, flow_type: 40, id: 'orders' });
    result.current.continueChat({ ...app, flow_type: 35, id: '9', slug: 'review' });
  });
  expect(open).toHaveBeenCalledWith(expect.stringMatching(/\/external-apps\/orders\/open$/), '_blank', 'noopener,noreferrer');
  expect(open).toHaveBeenCalledWith('/apps/review', '_blank', 'noopener');
});

it('keeps stopped web cards but never opens them or records a recent visit', async () => {
  const stopped = { ...app, flow_type: 35, slug: 'review', app_state: 'stopped' as const };
  mockList.mockResolvedValueOnce({ data: { list: [stopped], total: 1 } });
  const open = jest.spyOn(window, 'open').mockImplementation(() => null).mockClear();
  jest.mocked(recordUsedAppApi).mockClear();
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  expect(result.current.apps).toEqual([stopped]);
  act(() => result.current.continueChat(stopped));
  expect(open).not.toHaveBeenCalled();
  expect(recordUsedAppApi).not.toHaveBeenCalled();
  open.mockRestore();
});

it('filters stopped desktop cards without losing the second page and opens external in a narrow window', async () => {
  const env = client.getClientEnvironment();
  const desktop = jest.spyOn(client, 'getClientEnvironment').mockReturnValue({ ...env, channel: 'desktop' });
  const open = jest.spyOn(window, 'open').mockImplementation(() => null).mockClear();
  try {
    const stopped = { ...app, id: 'old', flow_type: 35, slug: 'review', app_state: 'stopped' as const };
    mockList.mockResolvedValueOnce({ data: { list: [stopped], total: 2 } })
      .mockResolvedValueOnce({ data: { list: [app], total: 2 } });
    const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
    await act(async () => { await result.current.fetchApps(); });
    expect(result.current.apps).toEqual([]);
    expect(result.current.hasMore).toBe(true);
    await act(async () => { result.current.loadMore(); });
    expect(result.current.apps).toEqual([app]);
    expect(result.current.hasMore).toBe(false);
    openExternalApp('orders', true, jest.fn());
    expect(open).toHaveBeenCalledWith(expect.stringMatching(/orders\/open$/), '_blank', 'noopener,noreferrer');
  } finally {
    open.mockRestore();
    desktop.mockRestore();
  }
});
