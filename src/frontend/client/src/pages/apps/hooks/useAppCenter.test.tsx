import { act, render, renderHook, screen } from '@testing-library/react';
import { useEffect, type PropsWithChildren, type ComponentType } from 'react';
import { getFrequently, pinAppApi, recordUsedAppApi } from '~/api/apps';
import type { AppItem } from '~/@types/app';
import { useAppCenter } from './useAppCenter';

// Exercise the existing store with its real provider; the product state model stays unchanged.
const { RecoilRoot } = jest.requireActual<{ RecoilRoot: ComponentType<PropsWithChildren> }>('recoil');
const mockShowToast = jest.fn();
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn(), useLocation: () => ({ pathname: '/apps' }) }));
jest.mock('~/api/apps', () => ({ getFrequently: jest.fn(), pinAppApi: jest.fn(), recordUsedAppApi: jest.fn() }));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: mockShowToast }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/pages/apps/appUtils', () => ({ getAppShareUrl: jest.fn() }));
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

it('reloads the active kind after a hosted app open is recorded', async () => {
  const opened = { ...app, id: 'hosted', slug: 'hosted', flow_type: 35, is_pinned: true };
  const other = { ...opened, id: 'other', slug: 'other' };
  const popup = jest.spyOn(window, 'open').mockReturnValue(null);
  try {
    mockList.mockResolvedValueOnce({ data: { list: [other, opened], total: 2 } })
      .mockResolvedValueOnce({ data: { list: [opened, other], total: 2 } });
    jest.mocked(recordUsedAppApi).mockResolvedValueOnce({ status_code: 200 });
    const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
    await act(async () => { result.current.setTypeFilter('hosted'); });
    await act(async () => { result.current.continueChat(opened); });
    expect(popup).toHaveBeenCalledWith('/apps/hosted', '_blank', 'noopener');
    expect(mockList).toHaveBeenNthCalledWith(2, 1, 20, 35);
    expect(result.current.apps).toEqual([opened, other]);
  } finally {
    popup.mockRestore();
  }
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

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => { resolve = done; });
  return { promise, resolve };
}

it('moves a pin immediately and silently reconciles all loaded pages without losing pagination', async () => {
  const rows = Array.from({ length: 42 }, (_, n) => ({ ...app, id: String(n), name: 'Row ' + n }));
  const save = deferred<{ status_code: number }>();
  const sync = deferred<{ data: { list: AppItem[]; total: number } }>();
  mockPin.mockReturnValueOnce(save.promise);
  mockList.mockResolvedValueOnce({ data: { list: rows.slice(0, 20), total: 42 } })
    .mockResolvedValueOnce({ data: { list: rows.slice(20, 40), total: 42 } })
    .mockReturnValueOnce(sync.promise)
    .mockResolvedValueOnce({ data: { list: rows.slice(40), total: 42 } });
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  await act(async () => { result.current.loadMore(); });
  act(() => { void result.current.togglePin(rows[27]); });
  expect(result.current.apps[0]).toMatchObject({ id: '27', is_pinned: true });
  act(() => { void result.current.togglePin(result.current.apps[0]); });
  expect(mockPin).toHaveBeenCalledTimes(1);
  await act(async () => { save.resolve({ status_code: 200 }); });
  expect(mockList).toHaveBeenLastCalledWith(1, 40, undefined);
  expect(result.current.loading).toBe(false);
  expect(result.current.apps).toHaveLength(40);
  const synced = result.current.apps.map((a, i) => i === 1 ? { ...a, name: 'Updated' } : a);
  await act(async () => { sync.resolve({ data: { list: synced, total: 42 } }); });
  expect(result.current.apps[1].name).toBe('Updated');
  await act(async () => { result.current.loadMore(); });
  expect(mockList).toHaveBeenLastCalledWith(3, 20, undefined);
  expect(result.current.apps).toHaveLength(42);
});

it('unpins by actual usage time and rolls back only the failed change', async () => {
  const middle = { ...app, id: 'middle', is_pinned: true, last_used_time: '2026-12-20T12:00:00' };
  const newer = { ...app, id: 'newer', last_used_time: '2026-12-21T12:00:00' };
  const older = { ...app, id: 'older', last_used_time: '2026-12-19T12:00:00' };
  const first = deferred<{ status_code: number }>();
  const second = deferred<{ status_code: number }>();
  mockList.mockResolvedValueOnce({ data: { list: [middle, newer, older], total: 3 } })
    .mockRejectedValueOnce(new Error('Offline'));
  mockPin.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  act(() => { void result.current.togglePin(middle); });
  expect(result.current.apps).toEqual([newer, { ...middle, is_pinned: false }, older]);
  act(() => { void result.current.togglePin(older); });
  await act(async () => { first.resolve({ status_code: 12015 }); });
  expect(result.current.apps).toEqual([{ ...older, is_pinned: true }, middle, newer]);
  await act(async () => { second.resolve({ status_code: 200 }); });
  expect(result.current.apps).toEqual([{ ...older, is_pinned: true }, middle, newer]);
  expect(result.current.loadError).toBe(false);
  expect(mockShowToast).toHaveBeenCalledTimes(1);
});

it('does not reload an unrelated category when a save finishes after switching', async () => {
  const hosted = { ...app, id: 'hosted', flow_type: 35 };
  const save = deferred<{ status_code: number }>();
  mockPin.mockReturnValueOnce(save.promise);
  mockList.mockResolvedValueOnce({ data: { list: [app], total: 1 } })
    .mockResolvedValueOnce({ data: { list: [hosted], total: 1 } });
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  act(() => { void result.current.togglePin(app); });
  await act(async () => { result.current.setTypeFilter('hosted'); });
  await act(async () => { save.resolve({ status_code: 200 }); });
  expect(mockList).toHaveBeenCalledTimes(2);
  expect(result.current.apps).toEqual([hosted]);
});

it('waits for a relevant pin before fetching the newly selected kind exactly once', async () => {
  const save = deferred<{ status_code: number }>();
  mockPin.mockReturnValueOnce(save.promise);
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  act(() => { void result.current.togglePin(app); });
  await act(async () => { result.current.setTypeFilter('assistant'); });
  expect(mockList).toHaveBeenCalledTimes(1);
  const pinned = { ...app, is_pinned: true };
  mockList.mockResolvedValueOnce({ data: { list: [pinned], total: 1 } });
  await act(async () => { save.resolve({ status_code: 200 }); });
  expect(mockList).toHaveBeenCalledTimes(2);
  expect(mockList).toHaveBeenLastCalledWith(1, 20, 5);
  expect(result.current.apps).toEqual([pinned]);
});

it('keeps search results visible during sync and ignores a late response from a previous kind', async () => {
  const sync = deferred<{ data: { list: AppItem[]; total: number } }>();
  const hosted = { ...app, id: 'hosted', name: 'Hosted', flow_type: 35 };
  mockList.mockResolvedValueOnce({ data: { list: [hosted, app], total: 2 } })
    .mockReturnValueOnce(sync.promise)
    .mockResolvedValueOnce({ data: { list: [hosted], total: 1 } });
  mockPin.mockResolvedValueOnce({ status_code: 200 });
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  act(() => { result.current.setSearchQuery('Assist'); });
  await act(async () => { await result.current.togglePin(app); });
  expect(result.current.apps).toEqual([{ ...app, is_pinned: true }]);
  expect(result.current.searchQuery).toBe('Assist');
  act(() => { result.current.setSearchQuery(''); });
  expect(result.current.apps).toHaveLength(2);
  await act(async () => { result.current.setTypeFilter('hosted'); });
  await act(async () => { sync.resolve({ data: { list: [app], total: 1 } }); });
  expect(result.current.apps).toEqual([hosted]);
});

it('keeps a new pin when an older background read returns in the same turn as its save', async () => {
  const other = { ...app, id: 'other' };
  const firstPinned = { ...app, is_pinned: true };
  const secondPinned = { ...other, is_pinned: true };
  const save = deferred<{ status_code: number }>();
  const oldRead = deferred<{ data: { list: AppItem[]; total: number } }>();
  mockList.mockResolvedValueOnce({ data: { list: [app, other], total: 2 } })
    .mockReturnValueOnce(oldRead.promise)
    .mockRejectedValueOnce(new Error('Refresh unavailable'));
  mockPin.mockResolvedValueOnce({ status_code: 200 }).mockReturnValueOnce(save.promise);
  const { result } = renderHook(() => useAppCenter(), { wrapper: RecoilRoot });
  await act(async () => { await result.current.fetchApps(); });
  await act(async () => { await result.current.togglePin(app); });
  act(() => { void result.current.togglePin(other); });
  await act(async () => {
    save.resolve({ status_code: 200 });
    oldRead.resolve({ data: { list: [firstPinned, other], total: 2 } });
  });
  expect(result.current.apps).toEqual([secondPinned, firstPinned]);
  expect(mockList).toHaveBeenCalledTimes(3);
});
