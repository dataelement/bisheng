import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  hostRenewalFresh,
  hostSessionManaged,
  recoverExpiredAccess,
  resetHostAuthRenewalForTests,
  waitForHostAuthRenewal,
} from './hostAuthRenewal';

type Listener = () => void;
const listeners = new Map<string, Set<Listener>>();
const fakeWindow = {
  BishengMobile: undefined as { postMessage?: (message: string) => void } | undefined,
  addEventListener(type: string, listener: Listener) {
    const set = listeners.get(type) ?? new Set<Listener>();
    set.add(listener);
    listeners.set(type, set);
  },
  removeEventListener(type: string, listener: Listener) {
    listeners.get(type)?.delete(listener);
  },
  dispatchEvent(event: { type: string }) {
    listeners.get(event.type)?.forEach(listener => listener());
    return true;
  },
};

beforeEach(() => {
  listeners.clear();
  fakeWindow.BishengMobile = undefined;
  resetHostAuthRenewalForTests();
  vi.stubGlobal('window', fakeWindow);
  vi.useFakeTimers();
});
afterEach(() => {
  resetHostAuthRenewalForTests();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('host auth renewal', () => {
  it('treats host mode, hostPending, and the mobile bridge as host-managed', () => {
    expect(hostSessionManaged({ snapshot: { refresh_mode: 'cookie' } })).toBe(false);
    expect(hostSessionManaged({ snapshot: { refresh_mode: 'host' } })).toBe(true);
    expect(hostSessionManaged({ hostPending: true, snapshot: null })).toBe(true);
    fakeWindow.BishengMobile = { postMessage: () => undefined };
    expect(hostSessionManaged({ snapshot: { refresh_mode: 'cookie' } })).toBe(true);
  });

  it('shares one wait across concurrent callers and rereads the session after tokenUpdated', async () => {
    const initialize = vi.fn().mockResolvedValue({ session_id: 'a' });
    const first = waitForHostAuthRenewal(initialize);
    const second = waitForHostAuthRenewal(initialize);
    fakeWindow.dispatchEvent({ type: 'tokenUpdated' });
    await expect(first).resolves.toBe(true);
    await expect(second).resolves.toBe(true);
    expect(initialize).toHaveBeenCalledTimes(1);
    expect(hostRenewalFresh()).toBe(true);
  });

  it('retries immediately after a fresh renewal without waiting again', async () => {
    const initialize = vi.fn().mockResolvedValue({ session_id: 'a' });
    const pending = waitForHostAuthRenewal(initialize);
    fakeWindow.dispatchEvent({ type: 'tokenUpdated' });
    await pending;
    initialize.mockClear();
    await expect(waitForHostAuthRenewal(initialize)).resolves.toBe(true);
    expect(initialize).toHaveBeenCalledTimes(1);
  });

  it('returns false when the host does not renew within 10 seconds', async () => {
    const pending = waitForHostAuthRenewal(async () => ({ session_id: 'a' }));
    await vi.advanceTimersByTimeAsync(10000);
    await expect(pending).resolves.toBe(false);
  });

  it('uses cookie refresh before asking the host', async () => {
    const auth = {
      snapshot: { refresh_mode: 'cookie' },
      refresh: vi.fn().mockResolvedValue(true),
      initialize: vi.fn(),
    };
    await expect(recoverExpiredAccess(auth)).resolves.toBe(true);
    expect(auth.initialize).not.toHaveBeenCalled();
  });
});
