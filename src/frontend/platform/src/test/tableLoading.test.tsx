import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useInfiniteCursorTable, useTable } from '@/util/hook';

afterEach(() => { vi.useRealTimers(); });

it('shows initial loading through the search debounce but keeps a silent refresh silent', async () => {
    vi.useFakeTimers();
    const api = vi.fn().mockResolvedValue({ data: [{ id: 1 }], total: 1 });
    const { result } = renderHook(() => useTable({ cancelLoadingWhenReload: true }, api));
    expect(result.current.loading).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(result.current.loading).toBe(false);
    act(() => result.current.reload());
    await act(async () => { await vi.advanceTimersByTimeAsync(600); });
    expect(api).toHaveBeenCalledTimes(2);
    expect(result.current.loading).toBe(false);
    expect(result.current.data).toEqual([{ id: 1 }]);
});

it('ignores failure of an obsolete cursor request and keeps rows on silent reload', async () => {
    let rejectFirst!: () => void;
    let finish!: () => void;
    const api = vi.fn()
        .mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject; }))
        .mockImplementationOnce(() => new Promise(resolve => {
            finish = () => resolve({ data: [{ id: 1 }], has_more: false });
        }))
        .mockImplementationOnce(() => new Promise(() => {}));
    const { result } = renderHook(() => useInfiniteCursorTable({ cancelLoadingWhenReload: true }, api));
    act(() => result.current.reload());
    await act(async () => { rejectFirst(); });
    expect(result.current.loading).toBe(true);
    await act(async () => { finish(); });
    expect(result.current.loading).toBe(false);
    act(() => result.current.reload());
    expect(result.current.loading).toBe(false);
    expect(result.current.data).toEqual([{ id: 1 }]);
});

it('does not show loading when automatic fetching is disabled', () => {
    const api = vi.fn();
    const { result } = renderHook(() => useTable({ unInitData: true }, api));
    expect(result.current.loading).toBe(false);
    expect(api).not.toHaveBeenCalled();
});
