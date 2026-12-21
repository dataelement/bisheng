import { normalizeApiError } from '@bisheng/api-client';
import request from './request';
import { createAssistantRuntimeContext, uploadAssistantRuntimeFile, getAssistantRuntimeFile, getAssistantRuntimeFileContent } from './assistantRuntime';

jest.mock('./request', () => ({ __esModule: true, default: { post: jest.fn(), postMultiPart: jest.fn(), get: jest.fn() } }));
beforeEach(() => jest.clearAllMocks());

it('reads bytes through the same scoped request wrapper and preserves binary errors', async () => {
    const blob = new Blob(['file bytes']);
    const controller = new AbortController();
    (request.get as jest.Mock).mockResolvedValueOnce(blob);
    expect(await getAssistantRuntimeFileContent('file/1', controller.signal)).toBe(blob);
    expect(request.get).toHaveBeenCalledWith('/api/v1/assistant/runtime/files/file%2F1', { responseType: 'blob', signal: controller.signal });
    const denied = Object.assign(new Error('unavailable'), { status_code: 10427 });
    (request.get as jest.Mock).mockRejectedValueOnce(denied);
    await expect(getAssistantRuntimeFileContent('file')).rejects.toBe(denied);
});

it.each(['v1', 'v3'])('unwraps the real response envelope for %s context creation', async version => {
    const context = { context_id: 'ctx', expires_at: '', upload_receipt: version === 'v3' ? 'short-receipt' : null };
    (request.post as jest.Mock).mockResolvedValue({ status_code: 200, data: context });
    expect(await createAssistantRuntimeContext('app', version)).toEqual(context);
});

it.each(['v1', 'v3'])('uploads multipart bytes and unwraps the %s file response', async version => {
    const uploaded = { file_id: 'original', file_name: 'one.txt', file_url: '/api/v1/assistant/runtime/files/original', content_hash: 'hash' };
    (request.postMultiPart as jest.Mock).mockResolvedValue({ status_code: 200, data: uploaded });
    const file = new File(['data'], 'one.txt');
    const context = { context_id: 'ctx', expires_at: '', upload_receipt: 'short-receipt' };
    expect(await uploadAssistantRuntimeFile('app', version, context, file)).toEqual(uploaded);
    const [url, form, options] = (request.postMultiPart as jest.Mock).mock.calls[0];
    expect(url).toBe(version === 'v3' ? '/api/v3/assistant/app/contexts/ctx/attachments' : '/api/v1/assistant/runtime/contexts/ctx/attachments');
    expect(form.get('file')).toBe(file);
    expect(options.headers).toEqual(version === 'v3' ? { 'X-Assistant-Upload-Receipt': 'short-receipt' } : undefined);
    expect(request.post).not.toHaveBeenCalled();
});

it('uses the browser scope for signed-in context creation', async () => {
    (request.post as jest.Mock).mockResolvedValue({ status_code: 200, data: { context_id: 'ctx' } });
    await createAssistantRuntimeContext('app', 'v1');
    expect(request.post).toHaveBeenCalledWith('/api/v1/assistant/runtime/contexts', { assistant_id: 'app', chat_id: undefined });
});

it('unwraps current metadata so an old card can preview the current file', async () => {
    const file = { file_id: 'file', file_name: 'one.txt', file_url: '/api/v1/assistant/runtime/files/file', content_hash: 'current-hash' };
    (request.get as jest.Mock).mockResolvedValue({ status_code: 200, data: file });
    expect(await getAssistantRuntimeFile('file')).toEqual(file);
    expect(request.get).toHaveBeenCalledWith('/api/v1/assistant/runtime/files/file/metadata');
});

it('uses the scoped public endpoint for public context creation', async () => {
    (request.post as jest.Mock).mockResolvedValue({ status_code: 200, data: { context_id: 'ctx' } });
    await createAssistantRuntimeContext('app', 'v3');
    expect(request.post).toHaveBeenCalledWith('/api/v3/assistant/app/contexts', { assistant_id: 'app', chat_id: undefined });
});

it('preserves the request wrapper denial and upload cancellation', async () => {
    const denied = Object.assign(new Error('denied'), { status_code: 10427 });
    (request.get as jest.Mock).mockRejectedValue(denied);
    await expect(getAssistantRuntimeFile('file')).rejects.toBe(denied);
    const controller = new AbortController();
    (request.postMultiPart as jest.Mock).mockRejectedValue(denied);
    await expect(uploadAssistantRuntimeFile('app', 'v1', { context_id: 'ctx', expires_at: '' }, new File(['data'], 'one.txt'), controller.signal)).rejects.toBe(denied);
    expect(request.postMultiPart).toHaveBeenCalledWith(expect.any(String), expect.any(FormData), expect.objectContaining({ signal: controller.signal }));
});

it('retries only workspace-busy responses and stops after two retries', async () => {
    const post = request.postMultiPart as jest.Mock;
    const busy = normalizeApiError({ status_code: 10428 }, { message: 'Workspace busy' });
    const file = new File(['data'], 'one.txt');
    const context = { context_id: 'ctx', expires_at: '' };
    post.mockRejectedValueOnce(busy).mockResolvedValueOnce({ data: { file_id: 'file' } });
    await expect(uploadAssistantRuntimeFile('app', 'v1', context, file)).resolves.toEqual({ file_id: 'file' });
    expect(post).toHaveBeenCalledTimes(2);
    post.mockClear().mockRejectedValue(busy);
    await expect(uploadAssistantRuntimeFile('app', 'v1', context, file)).rejects.toBe(busy);
    expect(post).toHaveBeenCalledTimes(3);
});
