import request from '@/controllers/request'
import type {
    DshAuthorization,
    DshDenial,
} from '@/types/dsh'

const malformed = () => new Error('Invalid DSH response')

export function validateAuthorization(
    value: DshAuthorization,
): DshAuthorization {
    if (
        !value ||
        typeof value.identity_ticket !== 'string' ||
        !value.identity_ticket ||
        typeof value.state !== 'string' ||
        !value.state ||
        !Number.isInteger(value.expires_in) ||
        value.expires_in < 1 ||
        value.expires_in > 60
    )
        throw malformed()
    validateLoopback(value.redirect_uri)
    return value
}
export function validateLoopback(redirectUri: string): void {
    const url = new URL(redirectUri)
    if (
        url.protocol !== 'http:' ||
        url.hostname !== '127.0.0.1' ||
        !url.port ||
        Number(url.port) < 1 ||
        url.pathname !== '/dsh/callback' ||
        url.search ||
        url.hash ||
        url.username ||
        url.password ||
        redirectUri !== `http://127.0.0.1:${url.port}/dsh/callback`
    )
        throw malformed()
}
export async function denyDsh(
    authId: string,
    signal?: AbortSignal,
): Promise<DshDenial> {
    const data: DshDenial = await request.post(
        '/api/v1/dsh/authorize',
        { auth_id: authId, decision: 'deny' },
        { signal, showError: false },
    )
    if (
        !data ||
        data.error !== 'access_denied' ||
        typeof data.state !== 'string' ||
        !data.state
    )
        throw malformed()
    validateLoopback(data.redirect_uri)
    return data
}
export async function authorizeDsh(
    authId: string,
    signal?: AbortSignal,
): Promise<DshAuthorization> {
    return validateAuthorization(
        await request.post(
            '/api/v1/dsh/authorize',
            { auth_id: authId },
            { signal, showError: false },
        ),
    )
}
