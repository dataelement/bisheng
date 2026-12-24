import { expect, it, vi } from 'vitest';
import request from '@/controllers/request';
import { getAssistantRuntimeFileContent } from './assistantRuntime';

vi.mock('@/controllers/request', () => ({ default: { get: vi.fn() } }));
it('uses the scoped binary transport and forwards its errors', async () => {
    const bytes = new Blob(['report']);
    const controller = new AbortController();
    vi.mocked(request.get).mockResolvedValueOnce(bytes);
    expect(await getAssistantRuntimeFileContent('file/1', controller.signal)).toBe(bytes);
    expect(request.get).toHaveBeenCalledWith('/api/v1/assistant/runtime/files/file%2F1', { responseType: 'blob', signal: controller.signal });
    const error = new Error('denied');
    vi.mocked(request.get).mockRejectedValueOnce(error);
    await expect(getAssistantRuntimeFileContent('file')).rejects.toBe(error);
});
