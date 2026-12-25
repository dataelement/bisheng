export type DshDenial = {
    error: 'access_denied'
    redirect_uri: string
    state: string
}
export type DshAuthorization = {
    identity_ticket: string
    redirect_uri: string
    state: string
    expires_in: number
}
