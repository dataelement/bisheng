import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useAttachmentObjectUrls } from './useAttachmentObjectUrls';

const file = { id: 'file-1', name: 'report.txt', url: '/api/v1/assistant/runtime/files/file-1', contentHash: 'v1', raw: {} };
beforeEach(() => {
  URL.createObjectURL = vi.fn().mockReturnValue('blob:authorized');
  URL.revokeObjectURL = vi.fn();
});
it('shares authorized reads and releases a superseded version and unmounted URLs', async () => {
  const load = vi.fn().mockResolvedValue(new Blob(['bytes']));
  const { result, unmount } = renderHook(() => useAttachmentObjectUrls(load));
  let first: Promise<string>;
  await act(async () => {
    first = result.current(file);
    expect(result.current(file)).toBe(first);
    expect(await first).toBe('blob:authorized');
  });
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => { await result.current({ ...file, contentHash: 'v2' }); });
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(1);
  unmount();
  expect(URL.revokeObjectURL).toHaveBeenCalledTimes(2);
});
it('does not create a preview on denial and permits a later retry', async () => {
  const denied = new Error('denied');
  const load = vi.fn().mockRejectedValueOnce(denied).mockResolvedValueOnce(new Blob(['bytes']));
  const { result } = renderHook(() => useAttachmentObjectUrls(load));
  await expect(result.current(file)).rejects.toBe(denied);
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  await expect(result.current(file)).resolves.toBe('blob:authorized');
});
it('aborts a pending read on unmount and discards late bytes', async () => {
  let finish!: (value: Blob) => void;
  const load = vi.fn((attachment: typeof file, signal: AbortSignal) => {
    expect(attachment).toBe(file);
    expect(signal.aborted).toBe(false);
    return new Promise<Blob>(resolve => { finish = resolve; });
  });
  const { result, unmount } = renderHook(() => useAttachmentObjectUrls(load));
  const pending = result.current(file);
  await Promise.resolve();
  unmount();
  expect(load.mock.calls[0][1].aborted).toBe(true);
  finish(new Blob(['late']));
  await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  expect(URL.createObjectURL).not.toHaveBeenCalled();
  await expect(result.current(file)).rejects.toMatchObject({ name: 'AbortError' });
  expect(load).toHaveBeenCalledTimes(1);
});
