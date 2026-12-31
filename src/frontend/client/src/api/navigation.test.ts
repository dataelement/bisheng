import { normalizeApiError } from '@bisheng/api-client';
import request from './request';
import { getNavigation } from './navigation';
jest.mock('./request', () => ({ __esModule: true, default: { get: jest.fn() } }));

test('only a missing endpoint selects legacy navigation', async () => {
  const get = jest.mocked(request.get);
  for (const httpStatus of [403, 500, 404]) {
    const error = normalizeApiError({ response: { status: httpStatus } }, { message: 'error' });
    get.mockRejectedValueOnce(error);
    const result = getNavigation(1, '4');
    if (httpStatus === 404) await expect(result).resolves.toBeNull();
    else await expect(result).rejects.toBe(error);
  }
});

test('rejects a stale layout for another user or tenant', async () => {
  const get = jest.mocked(request.get);
  const data = { tenant_id: 2, user_id: 4, entries: [], web_menu: [] };
  get.mockResolvedValue({ data, status_code: 200 });
  await expect(getNavigation(1, '4')).rejects.toThrow('scope');
  await expect(getNavigation(2, '3')).rejects.toThrow('scope');
  await expect(getNavigation(2, '4')).resolves.toEqual(data);
});
