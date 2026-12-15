import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { StrictMode } from 'react';
import { useRuntimeContext } from './useRuntimeContext';

afterEach(() => vi.useRealTimers());
it('discards the first development StrictMode mount and keeps the second context live', async () => {
    const api = { create: vi.fn().mockResolvedValueOnce({ context_id: 'discarded', expires_at: '' }).mockResolvedValueOnce({ context_id: 'live', expires_at: '' }), heartbeat: vi.fn(), close: vi.fn().mockResolvedValue({}) };
    const { result, unmount } = renderHook(() => useRuntimeContext({ identity: 'strict', debug: true, api, onError: vi.fn() }), { wrapper: StrictMode });
    await act(async () => { expect((await result.current()).context_id).toBe('live'); });
    expect(api.close).toHaveBeenCalledWith('discarded');
    unmount();
    expect(api.close).toHaveBeenCalledWith('live');
});
it('deduplicates first uploads, heartbeats each debug window, and revokes on pagehide', async () => {
    vi.useFakeTimers();
    const api = { create: vi.fn().mockResolvedValue({ context_id: 'one', expires_at: '' }), heartbeat: vi.fn().mockResolvedValue({}), close: vi.fn().mockResolvedValue({}) };
    const { result, unmount } = renderHook(() => useRuntimeContext({ identity: 'debug-1', debug: true, api, onError: vi.fn() }));
    await act(async () => { await Promise.all([result.current(), result.current()]); });
    expect(api.create).toHaveBeenCalledTimes(1);
    await act(async () => { vi.advanceTimersByTime(30_000); });
    expect(api.heartbeat).toHaveBeenCalledWith('one');
    act(() => window.dispatchEvent(new Event('pagehide')));
    expect(api.close).toHaveBeenCalledWith('one');
    unmount();
    expect(api.close).toHaveBeenCalledTimes(1);
});
it('closes a context that arrives after its debug window has already closed', async () => {
    let resolve: (value: { context_id: string; expires_at: string }) => void = () => {};
    const api = { create: vi.fn(() => new Promise<{ context_id: string; expires_at: string }>(done => { resolve = done; })), heartbeat: vi.fn(), close: vi.fn().mockResolvedValue({}) };
    const onError = vi.fn();
    const { result, unmount } = renderHook(() => useRuntimeContext({ identity: 'debug-2', debug: true, api, onError }));
    const pending = result.current();
    unmount();
    await act(async () => { resolve({ context_id: 'late', expires_at: '' }); await expect(pending).rejects.toThrow(); });
    expect(api.close).toHaveBeenCalledWith('late');
});
it('preserves formal conversation workspaces when the component unmounts', async () => {
    const api = { create: vi.fn().mockResolvedValue({ context_id: 'formal', expires_at: '' }), heartbeat: vi.fn(), close: vi.fn() };
    const { result, unmount } = renderHook(() => useRuntimeContext({ identity: 'chat-1', debug: false, api, onError: vi.fn() }));
    await act(async () => { await result.current(); });
    unmount();
    expect(api.close).not.toHaveBeenCalled();
});
