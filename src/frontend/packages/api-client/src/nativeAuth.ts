import { AuthSessionError, type AuthSessionMetadata } from './authTypes';

const EVENT = 'bisheng:native-auth';
const TIMEOUT_MS = 30000;
type HostWindow = Window & {
  BishengNativeAuth?: { postMessage(message: string): void };
  __bsTakeNativeAuth?: () => string;
};
type Identity = { session_id: string; user_id: string; tenant_id: string; refresh_mode: 'native' };

// Strip the deployment prefix before Axios joins paths or the tenant policy inspects them.
export function nativeApiPath(raw: string, baseURL?: string): string | undefined {
  if (baseURL === undefined) return;
  const base = new URL(baseURL || '/', location.origin);
  const url = new URL(raw, location.origin);
  if (base.origin !== location.origin || url.host !== location.host || !['https:', 'wss:'].includes(url.protocol)
      || url.username || url.password) return;
  const prefix = base.pathname.replace(/\/+$/, '').replace(/\/workspace$/, '');
  const relative = url.pathname.startsWith(prefix + '/') ? url.pathname.slice(prefix.length) : url.pathname;
  const api = relative.replace(/^\/workspace(?=\/api\/)/, '');
  if (api.startsWith('/api/')) return api + url.search + url.hash;
}

export function nativeStreamTarget(raw: string, baseURL?: string) {
  const target = new URL(raw, location.origin);
  const api = nativeApiPath(raw, baseURL);
  if (!api || baseURL === undefined) {
    return { target, url: raw, path: baseURL === undefined ? target.pathname : '' };
  }
  const path = new URL(api, location.origin).pathname;
  target.pathname = new URL(baseURL || '/', location.origin).pathname.replace(/\/+$/, '') + path;
  return { target, url: target.href, path };
}

function identity(session: AuthSessionMetadata): Identity {
  const id = (value: unknown) => {
    if ((typeof value === 'string' && value.trim()) || (typeof value === 'number' && Number.isSafeInteger(value))) {
      return String(value);
    }
    throw new AuthSessionError(409, 10658, 'session_changed', false);
  };
  if (session.refresh_mode !== 'native' || session.delivery_state !== 'BOUND') {
    throw new AuthSessionError(409, 10658, 'session_changed', false);
  }
  return { session_id: session.session_id, user_id: id(session.user?.id), tenant_id: id(session.tenant?.id), refresh_mode: 'native' };
}

/** One controlled main frame, bound to one login for its entire lifetime. */
export class NativeAuth {
  seq = 0;
  private view = window as HostWindow;
  private queue: string[] = [];
  private timer?: ReturnType<typeof setTimeout>;
  private pending?: Promise<AuthSessionMetadata>;
  private resolve?: (session: AuthSessionMetadata) => void;
  private reject?: (error: AuthSessionError) => void;
  private accepted?: AuthSessionMetadata;
  private candidate?: AuthSessionMetadata;
  private stopped = false;
  private confirmingLogout = false;
  private controller = new AbortController();
  signal(original?: AbortSignal): AbortSignal {
    if (!original) return this.controller.signal;
    return AbortSignal.any ? AbortSignal.any([original, this.controller.signal]) : original;
  }

  constructor(private selected: () => string | null,
    private inspect: () => Promise<AuthSessionMetadata>,
    private changed: (session: AuthSessionMetadata | null) => void) {}

  private send(message: object): void {
    const payload = JSON.stringify(message);
    try {
      if (typeof this.view.BishengNativeAuth?.postMessage === 'function') {
        this.view.BishengNativeAuth.postMessage(payload);
      } else if (this.queue.length < 8) {
        this.queue.push(payload);
      } else this.stop();
    } catch { this.stop(); }
  }

  private pause(): Promise<AuthSessionMetadata> {
    if (!this.pending) {
      this.pending = new Promise((resolve, reject) => { this.resolve = resolve; this.reject = reject; });
      // A proactive host update may have no request waiting yet.
      void this.pending.catch(() => undefined);
      this.timer = setTimeout(() => this.stop(), TIMEOUT_MS);
    }
    return this.pending;
  }

  wait(): Promise<AuthSessionMetadata> {
    if (this.stopped) return Promise.reject(new AuthSessionError(409, 10658, 'session_changed', false));
    if (this.pending) return this.pending;
    if (this.accepted) {
      const hint = this.selected();
      if (!hint) return this.renew();
      if (hint !== this.accepted.session_id) {
        this.stop();
        return Promise.reject(new AuthSessionError(409, 10658, 'session_changed', false));
      }
      return Promise.resolve(this.accepted);
    }
    const pending = this.pause();
    if (location.protocol !== 'https:' || this.view.top !== this.view) {
      this.stop();
      return pending;
    }
    this.view.addEventListener(EVENT, this.receive);
    if (typeof this.view.BishengNativeAuth?.postMessage !== 'function') {
      this.view.__bsTakeNativeAuth = () => this.queue.shift() ?? '';
    }
    this.send({ type: 'ready', v: 1, build: '3.2.0-alpha4-native-v1' });
    return pending;
  }

  assertReady(): void {
    if (this.stopped || !this.accepted || this.pending || this.selected() !== this.accepted.session_id) {
      throw new AuthSessionError(409, 10658, 'session_changed', false);
    }
  }

  renew(observed = this.seq): Promise<AuthSessionMetadata> {
    if (!this.accepted || this.stopped || this.pending || observed !== this.seq) return this.wait();
    const pending = this.pause();
    this.send({ type: 'refreshRequired', seq: this.seq });
    return pending;
  }

  requestLogout(): void {
    if (this.stopped || !this.accepted || this.confirmingLogout) return;
    if (this.pending) {
      void this.pending.then(() => this.requestLogout(), () => undefined);
      return;
    }
    this.confirmingLogout = true;
    this.pause();
    this.send({ type: 'logoutRequired', seq: this.seq });
  }

  private receive = (event: Event): void => {
    const msg = (event as CustomEvent).detail;
    if (!msg || !Number.isSafeInteger(msg.seq) || msg.seq <= 0 || msg.seq < this.seq || this.stopped) return;
    if (msg.type === 'sessionInvalidated') return this.stop();
    if (msg.type === 'sessionUpdated' && msg.seq > this.seq) {
      this.seq = msg.seq;
      this.pause();
      this.candidate = undefined;
      this.confirmingLogout = false;
      void this.readIdentity(msg.seq);
    } else if (msg.type === 'sessionAccepted' && msg.seq === this.seq) {
      const next = this.confirmingLogout ? this.accepted : this.candidate;
      if (!next) return;
      if (this.selected() !== next.session_id) return this.stop();
      clearTimeout(this.timer);
      this.accepted = next;
      this.candidate = undefined;
      this.confirmingLogout = false;
      this.pending = undefined;
      this.resolve?.(next);
      this.changed(next);
    }
  };

  private async readIdentity(seq: number): Promise<void> {
    const hint = this.selected();
    if (!hint) return this.send({ type: 'refreshRequired', seq });
    try {
      const session = await this.inspect();
      if (this.stopped || seq !== this.seq) return;
      const info = identity(session);
      if (hint !== session.session_id || this.selected() !== hint) return this.stop();
      if (this.accepted) {
        const previous = identity(this.accepted);
        if (previous.session_id !== info.session_id || previous.user_id !== info.user_id || previous.tenant_id !== info.tenant_id) {
          return this.stop();
        }
      }
      this.candidate = session;
      this.send({ type: 'identityReady', seq, ...info });
    } catch (error) {
      if (this.stopped || seq !== this.seq) return;
      if (error instanceof AuthSessionError && error.status === 401) return this.send({ type: 'refreshRequired', seq });
      this.stop();
    }
  }

  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    this.controller.abort();
    clearTimeout(this.timer);
    this.view.removeEventListener(EVENT, this.receive);
    delete this.view.__bsTakeNativeAuth;
    this.queue = [];
    this.accepted = undefined;
    this.candidate = undefined;
    this.reject?.(new AuthSessionError(409, 10658, 'session_changed', false));
    this.changed(null);
  }
}
