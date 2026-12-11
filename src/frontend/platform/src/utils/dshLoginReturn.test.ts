import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { loginRedirectUrl, rememberLoginReturn } from '@bisheng/api-client';
import { getLoginReturnTo } from './loginReturnTo';

const origin = 'http://bisheng.example';
function visit(path: string) {
    const url = new URL(path, origin);
    vi.stubGlobal('location', { origin, pathname: url.pathname, href: url.href });
}
beforeEach(() => { sessionStorage.clear(); visit('/'); });
afterEach(() => vi.unstubAllGlobals());

it('keeps the desktop return stable for both the login form and authenticated landing', () => {
    const target = origin + '/desktop-login?auth_id=fixture';
    visit(loginRedirectUrl('/', target));
    expect(getLoginReturnTo()).toBe(target);
    expect(getLoginReturnTo()).toBe(target);
});

it.each(['/label', '/404', '/admin', '/oauth-consent', '/desktop-login'])('does not consume or navigate a return from another page: %s', path => {
    rememberLoginReturn('/desktop-login?auth_id=fixture');
    visit(path);
    expect(getLoginReturnTo()).toBeNull();
    visit('/');
    expect(getLoginReturnTo()).toBe(origin + '/desktop-login?auth_id=fixture');
});

it('preserves SSO fallback in this tab on a login landing only', () => {
    rememberLoginReturn('/oauth-consent?request_id=fixture');
    expect(getLoginReturnTo()).toBe(origin + '/oauth-consent?request_id=fixture');
    visit('/label');
    expect(getLoginReturnTo()).toBeNull();
});

it.each(['https://evil.example/desktop-login', '//evil.example/desktop-login'])('rejects foreign URL targets: %s', target => {
    visit('/?return_to=' + encodeURIComponent(target));
    expect(getLoginReturnTo()).toBeNull();
});
