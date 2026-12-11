import request from './request';
import { createAssistantRuntimeContext, uploadAssistantRuntimeFile, getAssistantRuntimeFile } from './assistantRuntime';

jest.mock('./request', () => ({ __esModule: true, default: { post: jest.fn(), get: jest.fn() } }));
beforeEach(() => jest.clearAllMocks());

it('uses the browser scope for signed-in uploads', async () => {
    (request.post as jest.Mock).mockResolvedValue({ context_id: 'ctx' });
    await createAssistantRuntimeContext('app', 'v1');
    expect(request.post).toHaveBeenCalledWith('/api/v1/assistant/runtime/contexts', { assistant_id: 'app', chat_id: undefined });
    await uploadAssistantRuntimeFile('app', 'v1', { context_id: 'ctx', expires_at: '' }, new File(['data'], 'one.txt'));
    expect(request.post).toHaveBeenLastCalledWith('/api/v1/assistant/runtime/contexts/ctx/attachments', expect.any(FormData), expect.objectContaining({ signal: undefined }));
});

it('sends the public upload receipt only to the scoped public upload endpoint', async () => {
    await createAssistantRuntimeContext('app', 'v3');
    expect(request.post).toHaveBeenCalledWith('/api/v3/assistant/app/contexts', { assistant_id: 'app', chat_id: undefined });
    await uploadAssistantRuntimeFile('app', 'v3', { context_id: 'ctx', expires_at: '', upload_receipt: 'short-receipt' }, new File(['data'], 'one.txt'));
    expect(request.post).toHaveBeenLastCalledWith('/api/v3/assistant/app/contexts/ctx/attachments', expect.any(FormData), expect.objectContaining({ headers: { 'X-Assistant-Upload-Receipt': 'short-receipt' } }));
    await getAssistantRuntimeFile('file');
    expect(request.get).toHaveBeenCalledWith('/api/v1/assistant/runtime/files/file/metadata');
});
