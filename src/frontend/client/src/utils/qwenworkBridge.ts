type LoginState = {
  isAuthenticated?: boolean;
  user?: { id?: unknown };
};

type QwenWorkBridge = {
  invoke?: (method: string, params: Record<string, never>) => Promise<LoginState>;
  invokeSafe?: (
    method: string,
    params: Record<string, never>,
  ) => Promise<{ ok: boolean; data?: LoginState }>;
};

const QWENWORK_USER_AGENT = /(?:^|[\s(;])QwenWorkCN\/\d/i;

export function isQwenWorkClient(): boolean {
  return QWENWORK_USER_AGENT.test(navigator.userAgent);
}

export async function readQwenWorkUserId(): Promise<string | undefined> {
  const hostWindow = window as Window & { qwBridge?: QwenWorkBridge };
  // The desktop client can inject the bridge shortly after the page starts.
  for (let elapsed = 0; !hostWindow.qwBridge && elapsed < 1800; elapsed += 150) {
    await new Promise<void>((resolve) => window.setTimeout(resolve, 150));
  }
  const bridge = hostWindow.qwBridge;
  if (!bridge) return;

  const readLoginState = async () => {
    if (typeof bridge.invoke === 'function') return bridge.invoke('auth.getLoginState', {});
    const result = await bridge.invokeSafe?.('auth.getLoginState', {});
    return result?.ok ? result.data : undefined;
  };

  let timer: number | undefined;
  try {
    const state = await Promise.race([
      readLoginState(),
      new Promise<undefined>((resolve) => {
        timer = window.setTimeout(resolve, 2000);
      }),
    ]);
    const id = state?.user?.id;
    if (state?.isAuthenticated === true && typeof id === 'string' && /^[A-Za-z0-9._:@-]{1,128}$/.test(id)) {
      return id;
    }
  } finally {
    window.clearTimeout(timer);
  }
}
