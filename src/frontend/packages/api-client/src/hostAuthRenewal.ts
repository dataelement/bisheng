import { requestHostAuthRenewal } from './authCoordination';

const HOST_RENEWAL_WAIT_MS = 10000;
const HOST_RENEWAL_FRESH_MS = 2000;

export interface HostManagedAuth {
  hostPending?: boolean;
  snapshot?: { refresh_mode?: string } | null;
  refresh: () => Promise<boolean>;
  initialize: (force?: boolean) => Promise<unknown>;
}

let pending: Promise<boolean> | undefined;
let freshUntil = 0;
let listening = false;

function markFresh(): void {
  freshUntil = Date.now() + HOST_RENEWAL_FRESH_MS;
}

function ensureTokenListener(): void {
  if (listening || typeof window === 'undefined') return;
  listening = true;
  window.addEventListener('tokenUpdated', markFresh);
}

export function hostSessionManaged(auth: { hostPending?: boolean; snapshot?: { refresh_mode?: string } | null }): boolean {
  const bridge = typeof window !== 'undefined'
    && typeof (window as unknown as { BishengMobile?: { postMessage?: unknown } }).BishengMobile?.postMessage === 'function';
  return Boolean(auth.hostPending || auth.snapshot?.refresh_mode === 'host' || bridge);
}

export function hostRenewalFresh(): boolean {
  return Date.now() < freshUntil;
}

/** Wait for the native host to rewrite cookies, then re-read the shared session. */
export function waitForHostAuthRenewal(initialize: () => Promise<unknown>): Promise<boolean> {
  ensureTokenListener();
  if (hostRenewalFresh()) {
    return Promise.resolve(initialize()).then(session => Boolean(session)).catch(() => false);
  }
  if (pending) return pending;
  requestHostAuthRenewal();
  pending = new Promise<boolean>(resolve => {
    let settled = false;
    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      window.removeEventListener('tokenUpdated', onToken);
      pending = undefined;
      if (ok) markFresh();
      resolve(ok);
    };
    const timer = setTimeout(() => finish(false), HOST_RENEWAL_WAIT_MS);
    const onToken = () => {
      void Promise.resolve(initialize()).then(session => finish(Boolean(session))).catch(() => finish(false));
    };
    window.addEventListener('tokenUpdated', onToken);
  });
  return pending;
}

/** Cookie-mode refresh, or host-mode wait plus one session reread. */
export async function recoverExpiredAccess(auth: HostManagedAuth): Promise<boolean> {
  if (await auth.refresh()) return true;
  if (!hostSessionManaged(auth)) return false;
  return waitForHostAuthRenewal(() => auth.initialize(true));
}

export function resetHostAuthRenewalForTests(): void {
  pending = undefined;
  freshUntil = 0;
  listening = false;
}
