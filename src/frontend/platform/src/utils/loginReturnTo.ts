import { clearLoginReturn, loginRedirectUrl, readLoginReturn, rememberLoginReturn } from '@bisheng/api-client';

export function isLoginLanding(): boolean {
    const base = import.meta.env.BASE_URL.replace(/\/+$/, '');
    return [base || '/', base + '/', base + '/admin-login'].includes(location.pathname);
}

export function getLoginReturnTo(): string | null {
    return isLoginLanding() ? readLoginReturn() : null;
}

export function getLoginUrl(): string {
    return loginRedirectUrl(import.meta.env.BASE_URL, location.href);
}

export function isOAuthConsentPath(pathname: string = location.pathname): boolean {
    const base = import.meta.env.BASE_URL.replace(/\/+$/, '');
    return pathname === `${base}/oauth-consent`;
}

export function rememberOAuthConsentLoginReturnTo(): void {
    if (isOAuthConsentPath()) rememberLoginReturn(location.href);
    else if (isLoginLanding() && new URL(location.href).searchParams.has('return_to')) {
        const target = readLoginReturn();
        if (target) rememberLoginReturn(target);
        else clearLoginReturn();
    }
}

export function rememberDesktopLoginReturnTo(): void {
    if (location.pathname === '/desktop-login') rememberLoginReturn(location.href);
}
