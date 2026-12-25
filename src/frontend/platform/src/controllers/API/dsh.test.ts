import { describe, expect, it, vi } from 'vitest'
vi.mock('@/controllers/request', () => ({
    default: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
}))
import { validateAuthorization } from './dsh'

describe('DSH API contract boundaries', () => {
    it('rejects hostile callback URLs and incomplete ticket responses', () => {
        const valid = {
            identity_ticket: 'fixture',
            state: 'fixture',
            expires_in: 60,
            redirect_uri: 'http://127.0.0.1:49152/dsh/callback',
        }
        expect(validateAuthorization(valid)).toEqual(valid)
        for (const url of [
            'https://evil.example/dsh/callback',
            'http://localhost:1234/dsh/callback',
            'http://127.0.0.1:1234/dsh/callback?next=x',
            'http://user@127.0.0.1:1234/dsh/callback',
            'http://127.0.0.1/dsh/callback',
            'http://127.0.0.1:1234/x/../dsh/callback',
        ])
            expect(() =>
                validateAuthorization({ ...valid, redirect_uri: url }),
            ).toThrow()
        expect(() =>
            validateAuthorization({ ...valid, expires_in: 61 }),
        ).toThrow()
        expect(() =>
            validateAuthorization({ ...valid, identity_ticket: '' }),
        ).toThrow()
    })
})
