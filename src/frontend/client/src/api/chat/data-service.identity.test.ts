import request, { platformAuth } from '~/api/request';
import { getUser, logout } from './data-service';

const metadata = {
    session_id: 'a'.repeat(32), access_expires_at: '2030-01-01T00:00:00Z',
    refresh_expires_at: '2030-03-01T00:00:00Z', session_expires_at: '2030-03-01T00:00:00Z',
    refresh_mode: 'cookie' as const, delivery_state: 'BOUND' as const,
};
jest.mock('~/api/request', () => {
    const auth = {
        logout: jest.fn(), hostPending: false, snapshot: {
            session_id: 'a'.repeat(32), access_expires_at: '2030-01-01T00:00:00Z',
            refresh_expires_at: '2030-03-01T00:00:00Z', session_expires_at: '2030-03-01T00:00:00Z',
            refresh_mode: 'cookie' as const, delivery_state: 'BOUND' as const,
        },
    };
    return { __esModule: true, default: { get: jest.fn(), post: jest.fn() }, platformAuth: auth, logoutBrowserSession: () => auth.logout() };
});
const get = jest.mocked(request.get);

it.each(['000Case01', ` old account ${'x'.repeat(70)}`, null, undefined])('preserves the raw account independently of the display nickname: %j', async account => {
    get.mockResolvedValueOnce({ data: {
        user_id: 7, user_name: 'DisplayNickname', external_id: account, role: 'user', is_child_admin: true, has_workbench: true, web_menu: [],
        create_time: '', update_time: '',
    } });
    const user = await getUser();
    expect(user.username).toBe('DisplayNickname'); expect(user.name).toBe('DisplayNickname');
    expect(user.is_child_admin).toBe(true);
    expect(user.external_id).toBe(account ?? null);
    expect(user.external_id).not.toBe(user.username);
});

it('delegates logout to the shared controller without calling the legacy token endpoint', async () => {
    jest.mocked(platformAuth.logout).mockResolvedValueOnce(undefined);
    await expect(logout()).resolves.toEqual({ message: '' });
    expect(platformAuth.logout).toHaveBeenCalledTimes(1);
    expect(request.post).not.toHaveBeenCalled();
});
it('preserves failed remote revocation for the UI to report local-only logout', async () => {
    const failure = new Error('unconfirmed');
    jest.mocked(platformAuth.logout).mockRejectedValueOnce(failure);
    await expect(logout()).rejects.toBe(failure);
    expect(request.post).not.toHaveBeenCalled();
});

it('does not log out a host-mode account that has neither workspace nor management access', async () => {
    platformAuth.snapshot = { ...metadata, refresh_mode: 'host' };
    get.mockResolvedValueOnce({ data: {
        user_id: 7, user_name: 'Guest', role: 'user', web_menu: [],
        has_workbench: false, has_admin_console: false,
        create_time: '', update_time: '',
    } });
    await expect(getUser()).rejects.toThrow('no_permission');
    expect(platformAuth.logout).not.toHaveBeenCalled();
});

it('still logs out a cookie-mode account that has neither workspace nor management access', async () => {
    platformAuth.snapshot = { ...metadata, refresh_mode: 'cookie' };
    jest.mocked(platformAuth.logout).mockResolvedValueOnce(undefined);
    get.mockResolvedValueOnce({ data: {
        user_id: 7, user_name: 'Guest', role: 'user', web_menu: [],
        has_workbench: false, has_admin_console: false,
        create_time: '', update_time: '',
    } });
    await expect(getUser()).rejects.toThrow('no_permission');
    expect(platformAuth.logout).toHaveBeenCalledTimes(1);
});
