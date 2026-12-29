import { act, fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import McpAuthorized from "@/pages/McpAuthorized";
import { parseCallback, parseLoopbackCallback } from "@/pages/McpAuthorized/callback";
import zhBs from "../../public/locales/zh-Hans/bs.json";
import enBs from "../../public/locales/en-US/bs.json";

const zh = zhBs.mcpAuthorized;

// Use actual translations and retain the callback allowlist regression cases.
vi.mock("react-i18next", async () => {
  const bs = (await import("../../public/locales/zh-Hans/bs.json")).default as {
    mcpAuthorized: Record<string, string>;
  };
  return {
    useTranslation: () => ({
      t: (key: string) => bs.mcpAuthorized[key.replace("mcpAuthorized.", "")] ?? key,
    }),
  };
});

describe("parseLoopbackCallback", () => {
  it.each([
    "http://127.0.0.1:50241/callback?code=abc&state=s",
    "http://localhost:19999/callback?code=abc&state=s",
    "http://[::1]:8080/callback?code=abc",
  ])("accepts a loopback callback: %s", (raw) => {
    expect(parseLoopbackCallback(raw)).toBe(raw);
  });

  it.each([
    "https://evil.example.com/callback?code=abc",
    "http://evil.example.com/callback?code=abc",
    "http://127.0.0.1.evil.com/callback?code=abc",
    "http://localhost.evil.com:80/callback",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "//evil.example.com/callback",
    "/callback?code=abc",
    "ftp://127.0.0.1/callback",
    "http://user:pass@127.0.0.1:80/callback",
    "",
    null,
    undefined,
  ])("rejects anything that is not a plain loopback http URL: %s", (raw) => {
    expect(parseLoopbackCallback(raw as string)).toBeNull();
  });
});

describe("parseCallback", () => {
  it("classifies loopback and the Qwen desktop deep link", () => {
    expect(parseCallback("http://127.0.0.1:50241/callback?code=a")).toEqual({
      url: "http://127.0.0.1:50241/callback?code=a",
      kind: "loopback",
    });
    expect(parseCallback("qwenwork-cn://mcp-oauth?code=a&state=s")).toEqual({
      url: "qwenwork-cn://mcp-oauth?code=a&state=s",
      kind: "app",
    });
    expect(parseCallback("qwenwork-cn://mcp-oauth")?.kind).toBe("app");
  });

  it.each([
    "qwenwork-cn://evil?code=a",
    "qwenwork-cn://mcp-oauth.evil.com?code=a",
    "qwenwork-cn://user@mcp-oauth?code=a",
    "qwenwork-cn://mcp-oauth/extra?code=a",
    "qwenwork-cn://mcp-oauth?code=a#frag",
    "other-app://mcp-oauth?code=a",
    "javascript:alert(1)",
    "https://evil.example.com/callback",
  ])("rejects other schemes and hosts: %s", (raw) => {
    expect(parseCallback(raw)).toBeNull();
  });
});

describe("McpAuthorized page", () => {
  const original = window.location;
  let navigate = vi.fn();

  function openWith(search: string) {
    let href = "http://zhiyuan.test/mcp-authorized" + search;
    navigate = vi.fn();
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...original, search,
        get href() { return href; },
        set href(value: string) { navigate(value); href = value; },
      },
    });
  }

  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    Object.defineProperty(window, "location", { configurable: true, value: original });
  });

  it("offers an immediate link and navigates the top level to the loopback callback once", () => {
    const callback = "http://127.0.0.1:50241/callback?code=abc&state=s";
    openWith("?callback=" + encodeURIComponent(callback));

    const { container } = render(<McpAuthorized />);

    expect(screen.getByText(zh.title)).toBeTruthy();
    expect(container.querySelector("iframe")).toBeNull();
    const link = screen.getByText(zh.retry) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(callback);
    expect(navigate).not.toHaveBeenCalled();
    act(() => vi.advanceTimersByTime(300));
    expect(window.location.href).toBe(callback);
    act(() => vi.advanceTimersByTime(10000));
    expect(navigate).toHaveBeenCalledTimes(1);
  });

  it("does not claim the client is connected after attempting delivery", () => {
    openWith("?callback=" + encodeURIComponent("http://localhost:19999/callback?code=abc"));
    render(<McpAuthorized />);
    act(() => vi.advanceTimersByTime(10000));
    expect(screen.getByText(zh.desc)).toBeTruthy();
    expect(screen.getByText(zh.retry)).toBeTruthy();
    expect(enBs.mcpAuthorized.desc).toBe("Return to the app that requested authorization to check the connection status.");
  });

  it("for the Qwen deep link it navigates to it (no iframe), shows the opening hint and a fallback link", () => {
    const callback = "qwenwork-cn://mcp-oauth?code=abc&state=s";
    openWith("?callback=" + encodeURIComponent(callback));

    const { container } = render(<McpAuthorized />);

    expect(screen.getByText(zh.title)).toBeTruthy();
    expect(screen.getByText(zh.opening)).toBeTruthy();
    expect(container.querySelector("iframe")).toBeNull();
    expect((screen.getByText(zh.retry) as HTMLAnchorElement).getAttribute("href")).toBe(callback);
    expect(window.location.href).toBe("http://zhiyuan.test/mcp-authorized?callback=" + encodeURIComponent(callback));
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(window.location.href).toBe(callback);
    act(() => {
      vi.advanceTimersByTime(4100);
    });
    const link = screen.getByText(zh.retry) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(callback);
    expect(navigate).toHaveBeenCalledTimes(1);
  });

  it.each(["qwenwork-cn://mcp-oauth?code=abc&state=s", "http://localhost:19999/callback?code=abc&state=s"])("cancels delivery on unmount: %s", (callback) => {
    openWith("?callback=" + encodeURIComponent(callback));
    const before = window.location.href;
    const { unmount } = render(<McpAuthorized />);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
    act(() => vi.advanceTimersByTime(1000));
    expect(window.location.href).toBe(before);
  });

  it.each(["qwenwork-cn://mcp-oauth?code=abc&state=s", "http://localhost:19999/callback?code=abc&state=s"])("cancels the automatic attempt when the user follows the link: %s", (callback) => {
    openWith("?callback=" + encodeURIComponent(callback));
    render(<McpAuthorized />);
    const link = screen.getByRole("link", { name: zh.retry });
    // Prevent jsdom's unsupported native navigation; the component must not prevent it.
    const cancelDefault = (event: Event) => { expect(event.defaultPrevented).toBe(false); event.preventDefault(); };
    document.addEventListener("click", cancelDefault, { once: true });
    fireEvent.click(link);
    act(() => vi.advanceTimersByTime(10000));
    expect(navigate).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("leaves only one delivery timer under StrictMode", () => {
    const callback = "http://localhost:19999/callback?code=abc&state=s";
    openWith("?callback=" + encodeURIComponent(callback));
    render(<StrictMode><McpAuthorized /></StrictMode>);
    expect(vi.getTimerCount()).toBe(1);
    act(() => vi.advanceTimersByTime(300));
    expect(window.location.href).toBe(callback);
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(vi.getTimerCount()).toBe(0);
  });

  it("refuses an unknown app scheme", () => {
    openWith("?callback=" + encodeURIComponent("evil-app://mcp-oauth?code=abc"));

    const { container } = render(<McpAuthorized />);

    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(zh.invalid)).toBeTruthy();
  });

  it("uses the approved card and generic wording for either callback type", () => {
    openWith("?callback=" + encodeURIComponent("http://localhost:19999/callback?code=abc"));
    const { container } = render(<McpAuthorized />);
    expect(screen.getByRole("heading", { name: zh.title })).toBeTruthy();
    expect(screen.getByRole("link", { name: zh.retry })).toBeTruthy();
    expect(screen.getByText(zh.desc)).toBeTruthy();
    expect(container.querySelector(".mcp-success-card")).not.toBeNull();
    expect(container.textContent).not.toMatch(/千问|Qwen|WorkBuddy/i);
  });

  it("refuses a callback that is not a loopback address: no iframe, no link, only the explanation", () => {
    openWith("?callback=" + encodeURIComponent("https://evil.example.com/callback?code=abc"));

    const { container } = render(<McpAuthorized />);

    expect(container.querySelector("iframe")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(zh.invalid)).toBeTruthy();
  });

  it("without any callback it only explains, it never navigates anywhere", () => {
    openWith("");

    const { container } = render(<McpAuthorized />);

    expect(container.querySelector("iframe")).toBeNull();
    expect(screen.getByText(zh.invalid)).toBeTruthy();
  });

  it.each(["evil-app://mcp-oauth?code=abc", "https://evil.example.com/callback?code=abc", ""])("never schedules navigation for an invalid callback: %s", (callback) => {
    openWith("?callback=" + encodeURIComponent(callback));
    render(<McpAuthorized />);
    act(() => vi.advanceTimersByTime(10000));
    expect(navigate).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
    expect(screen.queryByRole("link")).toBeNull();
  });
  const attempt = "0123456789abcdef0123456789abcdef";
  it("deduplicates StrictMode events and preserves callback bytes and native manual navigation", () => {
    const callback = "qwenwork-cn://mcp-oauth?code=synthetic&state=s%2B1";
    const fetcher = vi.fn(() => new Promise<Response>(() => {}));
    vi.stubGlobal("fetch", fetcher);
    openWith("?callback=" + encodeURIComponent(callback) + "&attempt_id=" + attempt);
    render(<StrictMode><McpAuthorized /></StrictMode>);
    expect(screen.getByText(attempt)).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(300));
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
    const link = screen.getByRole("link", { name: zh.retry });
    const cancel = (e: Event) => { expect(e.defaultPrevented).toBe(false); e.preventDefault(); };
    document.addEventListener("click", cancel);
    fireEvent.click(link); fireEvent.click(link);
    document.removeEventListener("click", cancel);
    expect(link.getAttribute("href")).toBe(callback);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls.map(call => JSON.parse((call as unknown as [string, RequestInit])[1].body as string))).toEqual(
      ["page_ready", "auto_navigation_attempted", "manual_return_clicked"].map(event => ({attempt_id: attempt, event, source: "react_page"})));
    for (const call of fetcher.mock.calls) {
      const [url, options] = call as unknown as [string, RequestInit];
      expect(url).toBe("/mcp-connection-events");
      expect(options).toMatchObject({method:"POST", keepalive:true, credentials:"omit", referrerPolicy:"no-referrer", redirect:"error", mode:"cors", headers:{"Content-Type":"text/plain"}});
      expect(options.body).not.toContain("synthetic");
    }
  });

  it.each(["", "A".repeat(32), "a".repeat(31), "a".repeat(33), "<script>", attempt + "%0A", attempt + "&attempt_id=" + attempt])("never displays or reports an invalid/duplicate diagnostic id: %s", id => {
    const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
    const callback = "http://localhost:19999/callback?code=synthetic";
    openWith("?callback=" + encodeURIComponent(callback) + "&attempt_id=" + id);
    const {container} = render(<McpAuthorized />);
    act(() => vi.advanceTimersByTime(300));
    expect(fetcher).not.toHaveBeenCalled();
    expect(container.querySelector("[data-diagnostic-id]")).toBeNull();
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
  });

  it.each(["throw", "reject"])("telemetry %s cannot stop the manual link or timer", mode => {
    vi.stubGlobal("fetch", vi.fn(() => { if(mode === "throw") throw new Error("synthetic failure"); return Promise.reject(new Error("synthetic failure")); }));
    const callback = "http://localhost:19999/callback?code=synthetic";
    openWith("?callback=" + encodeURIComponent(callback) + "&attempt_id=" + attempt);
    render(<McpAuthorized />);
    act(() => vi.advanceTimersByTime(300));
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
    expect(screen.getByRole("link").getAttribute("href")).toBe(callback);
  });

  it("reports manual return once before 300ms and clears the StrictMode timer", () => {
    const fetcher = vi.fn(() => Promise.resolve({} as Response)); vi.stubGlobal("fetch", fetcher);
    openWith("?callback=" + encodeURIComponent("http://localhost:19999/callback?code=synthetic") + "&attempt_id=" + attempt);
    const {unmount} = render(<StrictMode><McpAuthorized /></StrictMode>);
    const cancel = (e: Event) => { expect(e.defaultPrevented).toBe(false); e.preventDefault(); };
    document.addEventListener("click", cancel);
    fireEvent.click(screen.getByRole("link")); fireEvent.click(screen.getByRole("link"));
    document.removeEventListener("click", cancel);
    act(() => vi.advanceTimersByTime(300)); unmount();
    expect(navigate).not.toHaveBeenCalled(); expect(vi.getTimerCount()).toBe(0);
    expect(fetcher.mock.calls.map(call => JSON.parse((call as unknown as [string, RequestInit])[1].body as string).event)).toEqual(["page_ready", "manual_return_clicked"]);
  });

  it("unmount prevents auto telemetry and navigation with a legal id", () => {
    const fetcher = vi.fn(() => Promise.resolve({} as Response)); vi.stubGlobal("fetch", fetcher);
    openWith("?callback=" + encodeURIComponent("http://localhost:19999/callback?code=synthetic") + "&attempt_id=" + attempt);
    const {unmount} = render(<StrictMode><McpAuthorized /></StrictMode>); unmount();
    act(() => vi.advanceTimersByTime(300));
    expect(fetcher).toHaveBeenCalledTimes(1); expect(navigate).not.toHaveBeenCalled();
  });

  it.each([404, 429])("collector HTTP %s cannot steal native return or retry events", status => {
    const fetcher = vi.fn(() => Promise.resolve({ok: false, status} as Response));
    vi.stubGlobal("fetch", fetcher);
    const callback = "http://localhost:19999/callback?code=synthetic&state=s%2B1";
    openWith("?callback=" + encodeURIComponent(callback) + "&attempt_id=" + attempt);
    render(<StrictMode><McpAuthorized /></StrictMode>);
    act(() => vi.advanceTimersByTime(300));
    expect(navigate).toHaveBeenCalledExactlyOnceWith(callback);
    const link = screen.getByRole("link", {name: zh.retry});
    const cancel = (e: Event) => { expect(e.defaultPrevented).toBe(false); e.preventDefault(); };
    document.addEventListener("click", cancel);
    fireEvent.click(link); fireEvent.click(link);
    document.removeEventListener("click", cancel);
    act(() => vi.advanceTimersByTime(10000));
    expect(link.getAttribute("href")).toBe(callback);
    expect(fetcher).toHaveBeenCalledTimes(3);
    expect(fetcher.mock.calls.map(call => JSON.parse((call as unknown as [string, RequestInit])[1].body as string).event))
      .toEqual(["page_ready", "auto_navigation_attempted", "manual_return_clicked"]);
    expect(navigate).toHaveBeenCalledTimes(1);
  });

});
