import { loginRedirectUrl } from '@bisheng/api-client';
import { getPlatformAdminPanelUrl } from './platformAdminUrl';

/** Auth-state sentinel dropped on the way out, mirroring the 401 interceptor. */
const AUTH_STATE_KEY = 'bs:auth-state';

/** Set once we hand the document over, so concurrent 401s can't double-navigate. */
let redirecting = false;

/**
 * The full location to come back to: pathname + query + hash.
 *
 * The share route encodes everything in the path (`/share/:token/:vid?`), but
 * other callers (article links, `?error=` deep links) carry state in the query,
 * and dropping it silently lands the user on a different page than they asked
 * for.
 */
export function buildReturnTo(): string {
  return `${location.pathname}${location.search}${location.hash}`;
}

/** Where the login form lives: the IdP when SSO is configured, else the platform app. */
export function getLoginUrl(): string {
  try {
    const thirdPartyLoginUrl = localStorage.getItem('THIRD_PARTY_LOGIN_URL');
    if (thirdPartyLoginUrl) {
      return thirdPartyLoginUrl;
    }
  } catch {
    /* ignore storage errors and fall through to the platform login */
  }
  const url = new URL(getPlatformAdminPanelUrl());
  if (url.pathname.endsWith('/admin')) url.pathname = url.pathname.slice(0, -5);
  return url.href;
}

/**
 * Hand the document over to the login page, remembering `returnTo` so the user
 * lands back here once authenticated.
 *
 * Idempotent: the first call wins. A page that fires several requests in
 * parallel produces several 401s, and each one used to assign
 * `location.href` again.
 *
 * `force` bypasses that guard. The guard exists to dedupe concurrent 401s, not
 * to veto user intent — a "log in" button must still work after an automatic
 * attempt has already been made, otherwise it is dead exactly when the
 * automatic path failed and the user needs it.
 */
export function redirectToLogin(
  returnTo: string = buildReturnTo(),
  { force = false }: { force?: boolean } = {},
): void {
  if (redirecting && !force) {
    return;
  }
  redirecting = true;

  // Drop the auth-state sentinel so the next successful /user/info is treated
  // as a fresh session and re-applies admin-configured chat defaults.
  try {
    localStorage.removeItem(AUTH_STATE_KEY);
  } catch {
    /* ignore storage errors */
  }

  location.href = loginRedirectUrl(getLoginUrl(), new URL(returnTo, location.origin).href);
}

/** Test-only: reset the one-shot guard between cases. */
export function __resetRedirectGuardForTests(): void {
  redirecting = false;
}
