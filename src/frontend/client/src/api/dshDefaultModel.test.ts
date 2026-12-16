// Default model feature: these calls handle their own failures. An offline poll or a failed
// save must not bring up the maintenance page (which unmounts the chat and its unsent draft),
// redirect on 403 or raise a global toast.
import request from './request';
import { getDefaultModel, saveDefaultModel } from './dsh';

jest.mock('./request', () => ({ __esModule: true, default: { get: jest.fn(), put: jest.fn() } }));

const quiet = { skipMaintenance: true, skip403Redirect: true, showError: false };
const ok = { status_code: 200, data: { personal: { mode: null, model_id: null, unavailable: false }, tenant: { model_id: null, visible: false }, effective: { source: 'last', model_id: null } } };

it('reads without a maintenance check, 403 redirect or global toast', async () => {
    jest.mocked(request.get).mockResolvedValue(ok);
    await getDefaultModel();
    expect(request.get).toHaveBeenCalledWith('/api/v1/dsh/me/default-model', expect.objectContaining(quiet));
});

it('saves the same way', async () => {
    jest.mocked(request.put).mockResolvedValue(ok);
    await saveDefaultModel({ mode: 'last' });
    expect(request.put).toHaveBeenCalledWith('/api/v1/dsh/me/default-model', { mode: 'last' }, expect.objectContaining(quiet));
});
