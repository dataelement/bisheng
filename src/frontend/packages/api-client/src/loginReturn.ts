const RETURN_KEY = 'bisheng:login-return';
const MAX_AGE_MS = 10 * 60 * 1000;

function sameOriginTarget(value: string): string | null {
  if (!value.trim()) return null;
  try {
    const url = new URL(value, location.origin);
    return url.origin === location.origin && !url.username && !url.password ? url.href : null;
  } catch { return null; }
}

/** Third-party SSO callbacks can drop the query; keep only this tab's fallback. */
export function rememberLoginReturn(value: string): void {
  const target = sameOriginTarget(value);
  if (!target) return;
  try { sessionStorage.setItem(RETURN_KEY, JSON.stringify({ target, at: Date.now() })); }
  catch { /* Local login still carries the target in its URL. */ }
}

export function loginRedirectUrl(loginUrl: string, returnTo: string): string {
  const target = sameOriginTarget(returnTo);
  if (!target) return loginUrl;
  rememberLoginReturn(target);
  const url = new URL(loginUrl, location.origin);
  if (url.origin === location.origin) url.searchParams.set('return_to', target);
  return url.href;
}

/** Login handlers may read twice before navigation; the URL remains authoritative. */
export function readLoginReturn(): string | null {
  const current = new URL(location.href);
  const values = current.searchParams.getAll('return_to');
  if (values.length) return values.length === 1 ? sameOriginTarget(values[0]) : null;
  try {
    const raw = sessionStorage.getItem(RETURN_KEY);
    if (!raw) return null;
    const { target, at } = JSON.parse(raw) as { target: string; at: number };
    if (typeof target !== 'string' || !Number.isFinite(at) || at > Date.now() || Date.now() - at > MAX_AGE_MS) {
      sessionStorage.removeItem(RETURN_KEY);
      return null;
    }
    return sameOriginTarget(target);
  } catch { return null; }
}

export function clearLoginReturn(): void {
  try { sessionStorage.removeItem(RETURN_KEY); } catch { /* Storage may be disabled. */ }
}
