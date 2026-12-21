import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { checkResourceAction } from '~/api/permission';
import {
  getAppPermissionResourceType,
  useLazyAppSharePermission,
} from './useLazyAppSharePermission';

jest.mock('~/api/permission', () => ({
  checkResourceAction: jest.fn(),
}));

jest.mock('~/utils/convos', () => ({ dateKeys: {} }));

const mockCheckResourceAction = checkResourceAction as jest.Mock;
const hosted = { id: 'app-1', flow_type: 35, app_state: 'online', slug: 'Doc_01' } as const;

function createWrapper(queryClient = new QueryClient()) {
  return function QueryWrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe('useLazyAppSharePermission', () => {
  beforeEach(() => jest.clearAllMocks());

  it('maps supported app flow types to permission resource types', () => {
    expect(getAppPermissionResourceType(10)).toBe('workflow');
    expect(getAppPermissionResourceType(5)).toBe('assistant');
    expect(getAppPermissionResourceType(35)).toBe('app');
    expect(getAppPermissionResourceType(1)).toBeNull();
  });

  it('loads share permission on demand and reuses the fresh result', async () => {
    mockCheckResourceAction.mockResolvedValue({ allowed: true });
    const { result } = renderHook(
      () => useLazyAppSharePermission({ id: 'flow-1', flow_type: 10 }),
      { wrapper: createWrapper() },
    );

    expect(result.current.canShare).toBe(false);
    expect(mockCheckResourceAction).not.toHaveBeenCalled();

    await act(async () => {
      await result.current.ensureSharePermission();
    });
    await waitFor(() => expect(result.current.canShare).toBe(true));

    await act(async () => {
      await result.current.ensureSharePermission();
    });
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(1);
    expect(mockCheckResourceAction).toHaveBeenCalledWith({
      resource_type: 'workflow',
      resource_id: 'flow-1',
      action: 'share',
    });
  });

  it('checks once per hosted card, never reusing a previous mount after a failed check', async () => {
    const wrapper = createWrapper();
    mockCheckResourceAction.mockResolvedValueOnce({ allowed: true })
      .mockRejectedValueOnce(new Error('Unavailable'));
    const first = renderHook(() => useLazyAppSharePermission(hosted), { wrapper });
    expect(first.result.current.canShare).toBe(false);
    expect(mockCheckResourceAction).not.toHaveBeenCalled();
    await act(async () => { await first.result.current.ensureSharePermission(); });
    await waitFor(() => expect(first.result.current.canShare).toBe(true));
    await act(async () => { await first.result.current.ensureSharePermission(); });
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(1);
    expect(mockCheckResourceAction).toHaveBeenCalledWith(
      { resource_type: 'app', resource_id: 'app-1', action: 'share' },
      { showError: false },
    );
    first.unmount();

    const second = renderHook(() => useLazyAppSharePermission(hosted), { wrapper });
    expect(second.result.current.canShare).toBe(false);
    await act(async () => { await second.result.current.ensureSharePermission(); });
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(2);
    expect(second.result.current.canShare).toBe(false);
  });

  it('hides an expired allow during a recheck and after a network failure', async () => {
    const client = new QueryClient();
    let rejectCheck: (reason: Error) => void = () => {};
    mockCheckResourceAction.mockResolvedValueOnce({ allowed: true })
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectCheck = reject; }));
    const { result } = renderHook(() => useLazyAppSharePermission(hosted), { wrapper: createWrapper(client) });
    await act(async () => { await result.current.ensureSharePermission(); });
    await waitFor(() => expect(result.current.canShare).toBe(true));
    await act(async () => { await client.invalidateQueries(); });
    await waitFor(() => expect(result.current.canShare).toBe(false));
    const pending = result.current.ensureSharePermission();
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(2);
    expect(result.current.canShare).toBe(false);
    await act(async () => {
      rejectCheck(new Error('Network unavailable'));
      await pending;
    });
    expect(result.current.canShare).toBe(false);
  });

  it('lets an explicit denial override an earlier lazy allow on a mounted card', async () => {
    mockCheckResourceAction.mockResolvedValueOnce({ allowed: true });
    const { result, rerender } = renderHook(
      (can_share: boolean | undefined) => useLazyAppSharePermission({ ...hosted, can_share }),
      { wrapper: createWrapper() },
    );
    await act(async () => { await result.current.ensureSharePermission(); });
    await waitFor(() => expect(result.current.canShare).toBe(true));
    rerender(false);
    await act(async () => { await result.current.ensureSharePermission(); });
    expect(result.current.canShare).toBe(false);
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(1);
  });

  it.each([true, false])('uses hosted can_share=%s without a lookup', async (can_share) => {
    const { result } = renderHook(() => useLazyAppSharePermission({ ...hosted, can_share }), {
      wrapper: createWrapper(),
    });
    await act(async () => { await result.current.ensureSharePermission(); });
    expect(result.current.canShare).toBe(can_share);
    expect(mockCheckResourceAction).not.toHaveBeenCalled();
  });

  it.each([false, undefined, 'true'])('requires explicit allowed=true, not %j', async (allowed) => {
    mockCheckResourceAction.mockResolvedValueOnce({ allowed });
    const { result } = renderHook(() => useLazyAppSharePermission(hosted), { wrapper: createWrapper() });
    await act(async () => { await result.current.ensureSharePermission(); });
    expect(mockCheckResourceAction).toHaveBeenCalledTimes(1);
    expect(result.current.canShare).toBe(false);
  });

  it('trusts an eager false result without issuing a lazy request', async () => {
    const { result } = renderHook(
      () => useLazyAppSharePermission({ id: 'assistant-1', flow_type: 5, can_share: false }),
      { wrapper: createWrapper() },
    );

    await act(async () => {
      await result.current.ensureSharePermission();
    });

    expect(result.current.canShare).toBe(false);
    expect(mockCheckResourceAction).not.toHaveBeenCalled();
  });
});
