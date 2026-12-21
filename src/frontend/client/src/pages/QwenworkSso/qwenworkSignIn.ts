/**
 * Seamless sign-in when this app is opened inside Qwen Office (千问办公) as an
 * embedded app (WebView, sidebar entry).
 *
 * Qwen Office hands embedded pages the employee's enterprise SSO token through
 * jsBridge `auth.getToken`. The backend checks that token with the SSO and
 * answers with our own credentials:
 *   1. `grant=session` signs this web app in (cookie + token), so the employee
 *      never sees a login form. The session is short; the page renews it.
 *   2. `grant=pat` gives a short-lived read-only token that is written into
 *      the knowledge connector through jsBridge `connector.saveConfig`, so the
 *      expert kit in Qwen Office chat works without its own authorization.
 *
 * The SSO token is used once per call and never stored, logged or put in a URL.
 * Both exchanges only ever go to this page's own origin, and the read-only
 * token is only ever written to a connector pointing at this origin.
 */

export type QwBridge = {
  invoke: (method: string, params?: Record<string, unknown>) => Promise<unknown>;
};

export type ExchangeFetch = (input: string, init: RequestInit) => Promise<Response>;

export type ConnectorTarget = {
  serverName: string;
  url: string;
  /** Shown in Qwen Office's connector list; omitted = the host's default. */
  displayName?: string;
};

export type SignInResult = {
  signedIn: boolean;
  accessToken?: string;
  /** Seconds until the web session expires. */
  sessionExpiresIn: number | null;
  connector?: { serverName: string; expiresAt: string | null };
  connectorError?: string;
};

export class QwenworkSignInError extends Error {
  constructor(
    public readonly reason: "not_in_qwenwork" | "no_token" | "exchange_failed" | "bad_config",
    message?: string,
  ) {
    super(message ?? reason);
    this.name = "QwenworkSignInError";
  }
}

export const DEFAULT_CONNECTOR_NAME = "zhiyuan";
const EXCHANGE_PATH = "api/v1/open-api/qwenwork/exchange";
// Connector names become object keys in the host's config: keep them plain.
const CONNECTOR_NAME_PATTERN = /^[A-Za-z0-9_-]{1,64}$/;
const RESERVED_NAMES = new Set(["__proto__", "constructor", "prototype"]);
// After a failed renewal, try again this soon instead of giving up for the day.
export const RETRY_DELAY_MS = 5 * 60_000;

type ExchangeEnvelope = { status_code?: number; status_message?: string; data?: Record<string, unknown> };

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function asString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** The bridge Qwen Office injects into embedded WebViews, if any. */
export function getQwBridge(win: Window = window): QwBridge | null {
  const bridge = (win as unknown as { qwBridge?: QwBridge }).qwBridge;
  return bridge && typeof bridge.invoke === "function" ? bridge : null;
}

/** Resolve ``path`` under ``base`` and insist it stays on ``origin``. */
function sameOriginUrl(base: string, path: string, origin: string): string {
  let resolved: URL;
  try {
    resolved = new URL(`${base.replace(/\/+$/, "")}/${path}`, origin);
  } catch {
    throw new QwenworkSignInError("bad_config", `invalid address: ${base}`);
  }
  if (resolved.origin !== new URL(origin).origin) {
    throw new QwenworkSignInError("bad_config", `address must be on ${origin}`);
  }
  return resolved.toString();
}

/** Only same-app relative paths are followed after sign-in. */
export function safeRedirect(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) return "/c/new";
  return raw;
}

async function fetchSsoToken(bridge: QwBridge): Promise<string> {
  let result: unknown;
  try {
    result = await bridge.invoke("auth.getToken");
  } catch {
    throw new QwenworkSignInError("no_token");
  }
  const token = asString(asRecord(result).token);
  if (!token) throw new QwenworkSignInError("no_token");
  return token;
}

async function exchange(
  fetchImpl: ExchangeFetch,
  apiBase: string,
  origin: string,
  ssoToken: string,
  grant: "session" | "pat",
): Promise<Record<string, unknown>> {
  // The SSO bearer must never leave this origin, whatever the build's base is.
  const url = sameOriginUrl(apiBase, EXCHANGE_PATH, origin);
  const response = await fetchImpl(url, {
    method: "POST",
    credentials: "include",
    headers: {
      Authorization: `Bearer ${ssoToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ grant }),
  });
  let body: ExchangeEnvelope = {};
  try {
    body = asRecord(await response.json()) as ExchangeEnvelope;
  } catch {
    body = {};
  }
  if (!response.ok || body.status_code !== 200 || !body.data) {
    throw new QwenworkSignInError("exchange_failed", body.status_message);
  }
  return body.data;
}

/**
 * Where the connector token goes. The admin sets these as environment
 * variables of the embedded-app link (`app.getEnv`); without them the knowledge
 * MCP on this same host is used under the default connector name. A name or
 * address that does not pass the checks is refused, never "fixed up".
 */
export async function resolveConnectorTarget(
  bridge: QwBridge,
  origin: string,
): Promise<ConnectorTarget | null> {
  let envVars: Record<string, unknown> = {};
  try {
    envVars = asRecord(asRecord(await bridge.invoke("app.getEnv")).envVars);
  } catch {
    envVars = {};
  }
  if (asString(envVars.ZHIYUAN_CONNECTOR_SYNC).toLowerCase() === "off") return null;

  const serverName = asString(envVars.ZHIYUAN_CONNECTOR_NAME) || DEFAULT_CONNECTOR_NAME;
  if (!CONNECTOR_NAME_PATTERN.test(serverName) || RESERVED_NAMES.has(serverName)) {
    throw new QwenworkSignInError("bad_config", `invalid connector name: ${serverName}`);
  }
  const configuredUrl = asString(envVars.ZHIYUAN_MCP_URL);
  const url = configuredUrl
    ? sameOriginUrl(configuredUrl, "", origin).replace(/\/$/, "")
    : sameOriginUrl("", "api/v2/mcp", origin);
  const displayName = asString(envVars.ZHIYUAN_CONNECTOR_DISPLAY_NAME);
  return { serverName, url, ...(displayName ? { displayName } : {}) };
}

/** Write (or refresh) the read-only token into the Qwen Office connector. */
export async function syncConnector(
  bridge: QwBridge,
  fetchImpl: ExchangeFetch,
  apiBase: string,
  origin: string,
  target: ConnectorTarget,
): Promise<{ serverName: string; expiresAt: string | null }> {
  const ssoToken = await fetchSsoToken(bridge);
  const issued = await exchange(fetchImpl, apiBase, origin, ssoToken, "pat");
  const plaintext = asString(issued.plaintext);
  if (!plaintext) throw new QwenworkSignInError("exchange_failed");
  await bridge.invoke("connector.saveConfig", {
    servers: {
      [target.serverName]: {
        type: "http",
        url: target.url,
        headers: { Authorization: `Bearer ${plaintext}` },
        ...(target.displayName
          ? { displayName: { zh: target.displayName, en: target.displayName } }
          : {}),
      },
    },
  });
  return { serverName: target.serverName, expiresAt: asString(issued.expires_at) || null };
}

/**
 * Sign this web app in, then hand the connector its token. A connector
 * failure does not undo the web sign-in: the page is usable either way.
 */
export async function runQwenworkSignIn(options: {
  bridge: QwBridge | null;
  fetchImpl: ExchangeFetch;
  apiBase: string;
  origin: string;
}): Promise<SignInResult> {
  const { bridge, fetchImpl, apiBase, origin } = options;
  if (!bridge) throw new QwenworkSignInError("not_in_qwenwork");

  const ssoToken = await fetchSsoToken(bridge);
  const session = await exchange(fetchImpl, apiBase, origin, ssoToken, "session");
  const accessToken = asString(session.access_token);
  const expiresIn = typeof session.expires_in === "number" ? session.expires_in : null;
  const result: SignInResult = {
    signedIn: true,
    sessionExpiresIn: expiresIn,
    ...(accessToken ? { accessToken } : {}),
  };

  try {
    const target = await resolveConnectorTarget(bridge, origin);
    if (target) result.connector = await syncConnector(bridge, fetchImpl, apiBase, origin, target);
  } catch (error) {
    result.connectorError = error instanceof Error ? error.message : String(error);
  }
  return result;
}

/**
 * When to renew: half of the earliest remaining lifetime among the web
 * session and the connector token, never sooner than a minute. The WebView
 * stays resident while the user switches away, so a timer keeps both alive.
 */
export function renewDelayMs(
  sessionExpiresIn: number | null,
  connectorExpiresAt: string | null,
  now: number = Date.now(),
): number | null {
  const remaining: number[] = [];
  if (sessionExpiresIn !== null && sessionExpiresIn > 0) remaining.push(sessionExpiresIn * 1000);
  if (connectorExpiresAt) {
    const expiry = Date.parse(connectorExpiresAt);
    if (!Number.isNaN(expiry)) remaining.push(expiry - now);
  }
  if (remaining.length === 0) return null;
  return Math.max(60_000, Math.floor(Math.min(...remaining) / 2));
}
