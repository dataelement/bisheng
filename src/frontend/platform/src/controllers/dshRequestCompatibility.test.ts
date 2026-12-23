import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
const captured = vi.hoisted(() => ({
    failed: null as null | ((value: unknown) => Promise<unknown>),
    success: null as null | ((value: unknown) => Promise<unknown>),
    toast: vi.fn(),
}))
vi.mock('axios', () => ({
    default: {
        defaults: {},
        create: () => ({
            interceptors: {
                request: { use: vi.fn() },
                response: {
                    use: (
                        success: (value: unknown) => Promise<unknown>,
                        failed: (value: unknown) => Promise<unknown>,
                    ) => {
                        captured.failed = failed
                        captured.success = success
                    },
                },
            },
        }),
    },
}))
vi.mock('@bisheng/ui', async () => {
const actual = await vi.importActual<typeof import('@bisheng/ui')>('@bisheng/ui');
const previous = await (() => ({ toast: captured.toast }))();
const hooks = Reflect.get(previous, 'useToast')?.() ?? {};
return { ...actual, notification: { ...actual.notification, open: Reflect.get(previous, 'toast') ?? Reflect.get(hooks, 'toast') ?? actual.notification.open }, toast: { ...actual.toast, show: Reflect.get(previous, 'message') ?? Reflect.get(hooks, 'message') ?? actual.toast.show } };
})
vi.mock('i18next', () => ({ default: { t: (key: string) => key, exists: () => false } }))
import './request'
import { getLoginReturnTo, rememberDesktopLoginReturnTo } from '@/utils/loginReturnTo'
import { isDshRequestRejected } from './API/dsh'
beforeEach(() => {
    captured.toast.mockClear()
    vi.spyOn(console, 'error').mockImplementation(() => {})
})
afterEach(() => vi.unstubAllGlobals())
describe('structured errors after shared request handling', () => {
    it('preserves business rejection evidence for every caller', async () => {
        const response = { status: 200, config: {}, data: { status_code: 26130, status_message: 'conflict' } }
        await expect(captured.success!(response)).rejects.toMatchObject({ status_code: 26130, httpStatus: 200 })
        const rejected = await captured.success!({ ...response, config: { preserveError: true } }).catch(error => error)
        expect(rejected).toMatchObject({ response })
        expect(isDshRequestRejected(rejected)).toBe(true)
        expect(isDshRequestRejected({ response: { status: 200, data: { status_code: 26125 } } })).toBe(false)
        expect(isDshRequestRejected({ response: { status: 503 } })).toBe(false)
    })
    it('retains full default rejection and shared toast', async () => {
        const failure = {
            config: {},
            response: {
                status: 409,
                data: { status_code: 29003, status_message: 'conflict' },
            },
        }
        await expect(captured.failed!(failure)).rejects.toMatchObject({ status_code: 29003, httpStatus: 409 })
        expect(captured.toast).toHaveBeenCalledTimes(1)
    })
    it('preserves transport evidence with the deprecated option too', async () => {
        const failure = {
            config: { preserveError: true },
            response: {
                status: 409,
                data: { status_code: 29003, status_message: 'conflict' },
            },
        }
        await expect(captured.failed!(failure)).rejects.toMatchObject({ cause: failure })
        expect(captured.toast).toHaveBeenCalledTimes(1)
    })
    it('retains cancellation behavior', async () => {
        const failure = { config: {}, code: 'ERR_CANCELED' }
        await expect(captured.failed!(failure)).rejects.toMatchObject({ cause: failure })
        expect(captured.toast).not.toHaveBeenCalled()
    })
})


describe('desktop login after an expired browser session', () => {
    it.each([[false, false], [false, true], [true, false], [true, true]])('preserves the authorization URL through 401; SSO=%s, previous session=%s', async (sso, hadSession) => {
        const origin = 'http://192.168.106.109:13001'
        const target = origin + '/desktop-login?auth_id=3fef33bd-3b9d-4f93-830a-87052298ef79'
        sessionStorage.clear()
        const values = new Map<string, string>(hadSession ? [['UUR_INFO', '1']] : [])
        if (sso) values.set('THIRD_PARTY_LOGIN_URL', 'https://idp.example/login')
        vi.stubGlobal('localStorage', {
            getItem: (key: string) => values.get(key) ?? null,
            setItem: (key: string, value: string) => values.set(key, value),
            removeItem: (key: string) => values.delete(key),
        })
        const currentLocation = { href: target, origin, pathname: '/desktop-login' }
        vi.stubGlobal('location', currentLocation)
        // Startup captures the URL before UserContext performs its first request.
        rememberDesktopLoginReturnTo()
        await expect(captured.failed!({ response: { status: 401 } })).rejects.toBeTruthy()
        if (sso) expect(currentLocation.href).toBe('https://idp.example/login')
        else if (hadSession) expect(new URL(currentLocation.href).searchParams.get('return_to')).toBe(target)
        else expect(currentLocation.href).toBe(target)
        currentLocation.href = origin + '/'
        currentLocation.pathname = '/'
        // Both the local form and SSO landing use the same one-shot consumer.
        expect(getLoginReturnTo()).toBe(target)
        expect(getLoginReturnTo()).toBe(target)
    })
})


it('preserves the native authorization-expired code for the consent page', async () => {
    const payload = { error: { code: 'authorization_expired', message: 'Authorization expired' }, request_id: 'fixture-expired' }
    const error = await captured.failed!({ config: { showError: false }, response: { status: 400, data: payload } }).catch(error => error)
    expect(error).toMatchObject({ kind: 'http', response: { status: 400, data: payload } })
    expect(captured.toast).not.toHaveBeenCalled()
})
