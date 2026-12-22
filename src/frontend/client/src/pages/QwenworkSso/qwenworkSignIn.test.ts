import {
  DEFAULT_CONNECTOR_NAME,
  QwenworkSignInError,
  renewDelayMs,
  runQwenworkSignIn,
  safeRedirect,
  type QwBridge,
} from "./qwenworkSignIn";

const SSO_TOKEN = "sso-token-from-qwenwork";

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- test double for an untyped host bridge
type Params = any;

function makeBridge(overrides: Record<string, (params?: Params) => unknown> = {}) {
  const calls: Array<{ method: string; params?: Params }> = [];
  const handlers: Record<string, (params?: Params) => unknown> = {
    "auth.getToken": () => ({ token: SSO_TOKEN, tokenType: "Bearer", expiresIn: 287 }),
    "app.getEnv": () => ({ envVars: {} }),
    "connector.saveConfig": () => ({ results: [{ success: true }] }),
    ...overrides,
  };
  const bridge: QwBridge = {
    invoke: jest.fn(async (method: string, params?: Params) => {
      calls.push({ method, params });
      const handler = handlers[method];
      if (!handler) throw new Error(`unexpected ${method}`);
      return handler(params);
    }),
  };
  return { bridge, calls };
}

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

function makeFetch(answers: { session?: unknown; pat?: unknown } = {}) {
  const requests: Array<{ url: string; init: RequestInit }> = [];
  const fetchImpl = jest.fn(async (url: string, init: RequestInit) => {
    requests.push({ url, init });
    const grant = JSON.parse(String(init.body)).grant as "session" | "pat";
    const fallback =
      grant === "session"
        ? { status_code: 200, data: { user_id: 7, user_name: "alice", tenant_id: 1, access_token: "jwt-abc", expires_in: 7200 } }
        : { status_code: 200, data: { id: 9, plaintext: "bs-pat-readonly", expires_at: "2026-12-01T20:00:00" } };
    return jsonResponse(200, answers[grant] ?? fallback);
  });
  return { fetchImpl, requests };
}

describe("Qwen Office seamless sign-in", () => {
  it("refuses outside Qwen Office instead of guessing", async () => {
    const { fetchImpl } = makeFetch();

    await expect(
      runQwenworkSignIn({ bridge: null, fetchImpl, apiBase: "/workspace/", origin: "https://kb.test" }),
    ).rejects.toMatchObject({ reason: "not_in_qwenwork" });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("signs the web app in with the SSO token as Bearer, never in the URL", async () => {
    const { bridge } = makeBridge();
    const { fetchImpl, requests } = makeFetch();

    const result = await runQwenworkSignIn({
      bridge,
      fetchImpl,
      apiBase: "/workspace/",
      origin: "https://kb.test",
    });

    expect(result.signedIn).toBe(true);
    expect(result.accessToken).toBe("jwt-abc");
    expect(result.sessionExpiresIn).toBe(7200);
    const [session] = requests;
    expect(session.url).toBe("https://kb.test/workspace/api/v1/open-api/qwenwork/exchange");
    expect(session.url).not.toContain(SSO_TOKEN);
    expect((session.init.headers as Record<string, string>).Authorization).toBe(`Bearer ${SSO_TOKEN}`);
    expect(session.init.credentials).toBe("include");
  });

  it("writes the read-only token into the connector on this host by default", async () => {
    const { bridge, calls } = makeBridge();
    const { fetchImpl } = makeFetch();

    const result = await runQwenworkSignIn({
      bridge,
      fetchImpl,
      apiBase: "/workspace/",
      origin: "https://kb.test",
    });

    const save = calls.find((call) => call.method === "connector.saveConfig");
    expect(save?.params.servers[DEFAULT_CONNECTOR_NAME]).toEqual({
      type: "http",
      url: "https://kb.test/api/v2/mcp",
      headers: { Authorization: "Bearer bs-pat-readonly" },
    });
    expect(result.connector).toEqual({ serverName: DEFAULT_CONNECTOR_NAME, expiresAt: "2026-12-01T20:00:00" });
  });

  it("follows the admin's connector name and address from the embedded-app env", async () => {
    const { bridge, calls } = makeBridge({
      "app.getEnv": () => ({
        envVars: {
          ZHIYUAN_CONNECTOR_NAME: "cofco-kb",
          ZHIYUAN_MCP_URL: "https://kb.test/zhiyuan/api/v2/mcp",
          ZHIYUAN_CONNECTOR_DISPLAY_NAME: "Zhiyuan",
        },
      }),
    });
    const { fetchImpl } = makeFetch();

    await runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" });

    const save = calls.find((call) => call.method === "connector.saveConfig");
    expect(Object.keys(save?.params.servers)).toEqual(["cofco-kb"]);
    expect(save?.params.servers["cofco-kb"].url).toBe("https://kb.test/zhiyuan/api/v2/mcp");
    expect(save?.params.servers["cofco-kb"].displayName).toEqual({ zh: "Zhiyuan", en: "Zhiyuan" });
  });

  it("can be told to leave the connector alone", async () => {
    const { bridge, calls } = makeBridge({
      "app.getEnv": () => ({ envVars: { ZHIYUAN_CONNECTOR_SYNC: "off" } }),
    });
    const { fetchImpl, requests } = makeFetch();

    const result = await runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" });

    expect(result.connector).toBeUndefined();
    expect(calls.some((call) => call.method === "connector.saveConfig")).toBe(false);
    expect(requests).toHaveLength(1);
  });

  it("keeps the web sign-in when only the connector step fails", async () => {
    const { bridge } = makeBridge({
      "connector.saveConfig": () => {
        throw new Error("FORBIDDEN");
      },
    });
    const { fetchImpl } = makeFetch();

    const result = await runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" });

    expect(result.signedIn).toBe(true);
    expect(result.connectorError).toBe("FORBIDDEN");
  });

  it("reports a refused exchange without signing in", async () => {
    const { bridge, calls } = makeBridge();
    const { fetchImpl } = makeFetch({ session: { status_code: 26062, status_message: "no account" } });

    await expect(
      runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" }),
    ).rejects.toBeInstanceOf(QwenworkSignInError);
    expect(calls.some((call) => call.method === "connector.saveConfig")).toBe(false);
  });

  it("reports a missing SSO token as such", async () => {
    const { bridge } = makeBridge({ "auth.getToken": () => ({ token: "" }) });
    const { fetchImpl } = makeFetch();

    await expect(
      runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" }),
    ).rejects.toMatchObject({ reason: "no_token" });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("never writes the token into a connector on another host", async () => {
    const { bridge, calls } = makeBridge({
      "app.getEnv": () => ({ envVars: { ZHIYUAN_MCP_URL: "https://attacker.test/mcp" } }),
    });
    const { fetchImpl, requests } = makeFetch();

    const result = await runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" });

    expect(result.signedIn).toBe(true);
    expect(result.connectorError).toContain("https://kb.test");
    expect(calls.some((call) => call.method === "connector.saveConfig")).toBe(false);
    // The read-only token is not even requested.
    expect(requests).toHaveLength(1);
  });

  it("refuses connector names that are not plain identifiers", async () => {
    for (const name of ["__proto__", "a b", "x".repeat(65)]) {
      const { bridge, calls } = makeBridge({
        "app.getEnv": () => ({ envVars: { ZHIYUAN_CONNECTOR_NAME: name } }),
      });
      const { fetchImpl } = makeFetch();

      const result = await runQwenworkSignIn({ bridge, fetchImpl, apiBase: "/", origin: "https://kb.test" });

      expect(result.connectorError).toContain("invalid connector name");
      expect(calls.some((call) => call.method === "connector.saveConfig")).toBe(false);
    }
  });

  it("never sends the SSO token off this origin, even with an absolute build base", async () => {
    const { bridge } = makeBridge();
    const { fetchImpl } = makeFetch();

    await expect(
      runQwenworkSignIn({ bridge, fetchImpl, apiBase: "https://elsewhere.test/", origin: "https://kb.test" }),
    ).rejects.toMatchObject({ reason: "bad_config" });
    expect(fetchImpl).not.toHaveBeenCalled();
  });

  it("follows only same-app relative redirects", () => {
    expect(safeRedirect("/knowledge")).toBe("/knowledge");
    for (const raw of [null, "", "https://evil.test", "//evil.test", "/\\evil.test", "knowledge"]) {
      expect(safeRedirect(raw)).toBe("/c/new");
    }
  });

  it("renews at half of the earliest remaining lifetime", () => {
    const now = Date.parse("2026-12-01T08:00:00Z");

    // Session (2 h) ends before the connector token (12 h).
    expect(renewDelayMs(7200, "2026-12-01T20:00:00Z", now)).toBe(3600 * 1000);
    expect(renewDelayMs(null, "2026-12-01T20:00:00Z", now)).toBe(6 * 3600 * 1000);
    expect(renewDelayMs(30, null, now)).toBe(60_000);
    expect(renewDelayMs(null, null, now)).toBeNull();
    expect(renewDelayMs(null, "not a date", now)).toBeNull();
  });
});
