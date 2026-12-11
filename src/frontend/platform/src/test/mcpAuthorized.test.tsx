import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import McpAuthorized from "@/pages/McpAuthorized";
import { parseCallback, parseLoopbackCallback } from "@/pages/McpAuthorized/callback";
import zhBs from "../../public/locales/zh-Hans/bs.json";

const zh = zhBs.mcpAuthorized;

// 授权成功页：网关在未登录授权完成后把原标签带到这里，URL 里带 callback=<千问本地回调地址>。
// 页面显示中文成功提示，并用隐藏 iframe 把授权码交给千问的本地回调。
// 安全要求：callback 只能是本机回环地址，否则这个页面就成了开放跳转。

// 文案取自真实的中文语言包，既不在测试里写死中文（Ledger #28），也顺带校验语言包里有这些键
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

  function openWith(search: string) {
    Object.defineProperty(window, "location", {
      configurable: true,
      value: { ...original, search, href: "http://zhiyuan.test/mcp-authorized" + search },
    });
  }

  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(window, "location", { configurable: true, value: original });
  });

  it("shows the success text, delivers the code through a hidden iframe and offers a fallback link", () => {
    const callback = "http://127.0.0.1:50241/callback?code=abc&state=s";
    openWith("?callback=" + encodeURIComponent(callback));

    const { container } = render(<McpAuthorized />);

    expect(screen.getByText(zh.title)).toBeTruthy();
    const frame = container.querySelector("iframe");
    expect(frame).not.toBeNull();
    expect(frame!.getAttribute("src")).toBe(callback);
    expect(frame!.style.display).toBe("none");
    // 保底链接在 4 秒后露出，指向同一个回调地址（普通跳转）
    expect(screen.queryByText(zh.retry)).toBeNull();
    act(() => {
      vi.advanceTimersByTime(4100);
    });
    const link = screen.getByText(zh.retry) as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe(callback);
  });

  it("once the iframe has loaded it says the page can be closed", () => {
    openWith("?callback=" + encodeURIComponent("http://localhost:19999/callback?code=abc"));
    const { container } = render(<McpAuthorized />);

    expect(screen.getByText(zh.delivering)).toBeTruthy();
    act(() => {
      container.querySelector("iframe")!.dispatchEvent(new Event("load"));
    });

    expect(screen.getByText(zh.desc)).toBeTruthy();
  });

  it("for the Qwen deep link it navigates to it (no iframe), shows the opening hint and a fallback link", () => {
    const callback = "qwenwork-cn://mcp-oauth?code=abc&state=s";
    openWith("?callback=" + encodeURIComponent(callback));

    const { container } = render(<McpAuthorized />);

    expect(screen.getByText(zh.title)).toBeTruthy();
    expect(screen.getByText(zh.opening)).toBeTruthy();
    expect(container.querySelector("iframe")).toBeNull();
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
  });

  it("refuses an unknown app scheme", () => {
    openWith("?callback=" + encodeURIComponent("evil-app://mcp-oauth?code=abc"));

    const { container } = render(<McpAuthorized />);

    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText(zh.invalid)).toBeTruthy();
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
});
