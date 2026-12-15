import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearLoginReturn, loginRedirectUrl, readLoginReturn, rememberLoginReturn } from './loginReturn';

const origin = 'https://bisheng.example';
function tab(path = '/') {
  const values = new Map<string, string>();
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  });
  visit(path);
  return values;
}
function visit(path: string) {
  const url = new URL(path, origin);
  vi.stubGlobal('location', { origin, href: url.href, pathname: url.pathname });
}
beforeEach(() => { tab(); });
afterEach(() => vi.unstubAllGlobals());

it('carries the complete desktop target in the login URL and supports repeated reads', () => {
  const target = origin + '/desktop-login?auth_id=fixture&source=desktop#consent';
  const login = loginRedirectUrl('/admin-login', target);
  expect(new URL(login).searchParams.get('return_to')).toBe(target);
  visit(login);
  expect(readLoginReturn()).toBe(target);
  expect(readLoginReturn()).toBe(target);
});

it('does not let an unrelated tab consume the initiating tab return', () => {
  const firstTab = tab();
  const login = loginRedirectUrl('/', '/desktop-login?auth_id=first');
  tab();
  expect(readLoginReturn()).toBeNull();
  expect(firstTab.size).toBe(1);
  visit(login);
  expect(readLoginReturn()).toBe(origin + '/desktop-login?auth_id=first');
});

it('ignores legacy shared localStorage return targets', () => {
  vi.stubGlobal('localStorage', { getItem: () => '/desktop-login?auth_id=another-tab' });
  expect(readLoginReturn()).toBeNull();
});

it.each(['', ' ', 'https://evil.example/desktop-login', '//evil.example/', 'javascript:alert(1)', 'https://user:pass@bisheng.example/'])('rejects unsafe URL target %s', target => {
  visit('/?return_to=' + encodeURIComponent(target));
  expect(readLoginReturn()).toBeNull();
});

it('rejects ambiguous targets instead of using the SSO fallback', () => {
  rememberLoginReturn('/desktop-login?auth_id=fallback');
  visit('/?return_to=%2Ffirst&return_to=%2Fsecond');
  expect(readLoginReturn()).toBeNull();
});

it('preserves an SSO return only in this tab and expires it', () => {
  const now = Date.now();
  vi.spyOn(Date, 'now').mockReturnValue(now);
  expect(loginRedirectUrl('https://idp.example/login', '/oauth-consent?request_id=fixture')).toBe('https://idp.example/login');
  expect(readLoginReturn()).toBe(origin + '/oauth-consent?request_id=fixture');
  vi.mocked(Date.now).mockReturnValue(now + 600001);
  expect(readLoginReturn()).toBeNull();
  vi.restoreAllMocks();
});

it('still returns from a local login when session storage is unavailable', () => {
  vi.stubGlobal('sessionStorage', { getItem: () => { throw new Error('disabled'); }, setItem: () => { throw new Error('disabled'); } });
  const login = loginRedirectUrl('/', '/desktop-login?auth_id=fixture');
  visit(login);
  expect(readLoginReturn()).toBe(origin + '/desktop-login?auth_id=fixture');
  expect(() => clearLoginReturn()).not.toThrow();
});
