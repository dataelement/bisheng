import { useEffect, useRef, useState } from 'react';
import { platformAuth } from '~/api/request';
import { redirectToLogin } from '~/utils/loginRedirect';

// Only a dedicated TLS listener can opt into a non-opaque frame. Never accept a URL.
async function hostedOrigin(signal: AbortSignal): Promise<string> {
  const url = new URL(location.origin);
  if (url.protocol !== 'https:' || url.port) return '';
  const response = await fetch('/workspace/hosted-workspace.json', {
    signal, cache: 'no-store', redirect: 'error', credentials: 'same-origin',
  });
  if (response.status === 404) return '';
  if (!response.ok) throw new Error('Workspace gateway unavailable');
  if (!/^application\/json(?:;|$)/i.test(response.headers.get('content-type') ?? '')) return '';
  if ((await response.json())?.port !== 8443) throw new Error('Invalid workspace port');
  url.port = '8443';
  return url.origin;
}

type Notice = 'gateway' | 'failed' | 'interrupted' | 'blocked' | null;

export function useHostedSession(slug: string, web: boolean, suspended = false) {
  const [attempt, setAttempt] = useState(0);
  const frame = useRef<HTMLIFrameElement>(null);
  const [origin, setOrigin] = useState<string | null>(web && location.protocol === 'https:' ? null : '');
  const [notice, setNotice] = useState<Notice>(null);
  const [generation, setGeneration] = useState(0);
  const retry = useRef<() => void>(() => {});
  const reload = () => setGeneration(value => value + 1);

  useEffect(() => {
    if (suspended || !web || location.protocol !== 'https:') return;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 5000);
    let active = true;
    let pending = false;
    let failed = false;
    let rejectedDocument = false;
    let interrupted = false;
    let lastReload = 0;
    let lastCheck = 0;
    let timer: number | undefined;
    let dedicated = '';
    const session = platformAuth.snapshot?.session_id;

    async function check() {
      if (!active || pending || platformAuth.requiresReload) return;
      pending = true;
      lastCheck = Date.now();
      try {
        if (!platformAuth.snapshot) {
          redirectToLogin();
          return;
        }
        const valid = await platformAuth.refresh();
        if (!active || platformAuth.requiresReload || platformAuth.snapshot?.session_id !== session) return;
        if (!valid) throw new Error('Session unavailable');
        failed = false;
        setOrigin(dedicated);
        // Only the proxy's rejected document may be reloaded. Never replay an app request.
        if (rejectedDocument) {
          rejectedDocument = false;
          if (lastReload && Date.now() - lastReload < 15000) {
            setNotice('blocked');
            return;
          }
          lastReload = Date.now();
          reload();
        }
        setNotice(interrupted ? 'interrupted' : null);
        interrupted = false;
      } catch (error) {
        if (!active || platformAuth.requiresReload) return;
        const failure = error as { status?: number; retryable?: boolean };
        if (failure?.status === 401 && failure.retryable === false && !platformAuth.snapshot) {
          redirectToLogin();
          return;
        }
        failed = true;
        setNotice('failed');
      } finally {
        pending = false;
      }
    }

    function onMessage(event: MessageEvent) {
      if (!frame.current || event.origin !== dedicated || event.source !== frame.current.contentWindow ||
        event.data?.type !== 'bisheng:hosted-login' || event.data.slug !== slug) return;
      rejectedDocument = true;
      void check();
    }
    function observe() {
      if (document.hidden || failed || pending || platformAuth.requiresReload) return;
      const elapsed = Date.now() - lastCheck;
      // A shared-host hint is untrusted. It can only request a platform session check.
      if (elapsed > 1500 && document.cookie.split(/;\s*/).includes('bs_hosted_renew=' + slug)) {
        document.cookie = 'bs_hosted_renew=; Path=/; Max-Age=0; Secure; SameSite=Strict';
        interrupted = true;
        void check();
      } else if (elapsed > 30000 && platformAuth.snapshot &&
        Date.parse(platformAuth.snapshot.access_expires_at) - Date.now() <= 60000) {
        void check();
      }
    }
    retry.current = () => { void check(); };
    void hostedOrigin(controller.signal).then(value => {
      window.clearTimeout(timeout);
      if (!active) return;
      if (!value || platformAuth.snapshot?.refresh_mode === 'host') {
        setNotice(null);
        setOrigin('');
        return;
      }
      dedicated = value;
      window.addEventListener('message', onMessage);
      document.addEventListener('visibilitychange', observe);
      timer = window.setInterval(observe, 1000);
      void check();
    }).catch(() => {
      window.clearTimeout(timeout);
      if (!active) return;
      retry.current = () => setAttempt(value => value + 1);
      setNotice('gateway');
    });
    return () => {
      active = false;
      controller.abort();
      window.clearTimeout(timeout);
      window.clearInterval(timer);
      window.removeEventListener('message', onMessage);
      document.removeEventListener('visibilitychange', observe);
    };
  }, [slug, web, suspended, attempt]);
  return { frame, origin, notice, generation, dismiss: () => setNotice(null), refresh: () => {
    if (notice === 'failed' || notice === 'gateway') retry.current();
    else { setNotice(null); reload(); }
  } };
}
