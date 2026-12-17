import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  document.body.replaceChildren();
});

it.each(["platform", "client"])("%s replaces cached startup artwork and clears stale animation", async (app) => {
  const cache = JSON.stringify({ loading: { icon: { url: "/old.svg" }, animation: "animate-spin" } });
  const runtime = readFileSync(`../${app}/public/assets/bisheng/brand-runtime.js`, "utf8");
  const loading = { icon: null, animation: "" };
  const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ data: { loading } }) }));
  const host = {
    fetch,
    localStorage: { getItem: () => cache, setItem: vi.fn() },
    BRAND_CONFIG: window.BRAND_CONFIG,
    __BRAND_CONFIG_READY__: undefined as Promise<unknown> | undefined,
  };
  document.body.innerHTML = '<svg id="brand-startup" style="display:none"></svg>';
  runInNewContext(runtime, { window: host, document, fetch, URL, navigator });
  expect(host.BRAND_CONFIG?.URLLoadingIcon).toBe("/old.svg");
  await host.__BRAND_CONFIG_READY__;
  expect(host.BRAND_CONFIG?.loading?.icon).toBeNull();
  expect(host.BRAND_CONFIG?.loadingAnimation).toBe("");
  expect(document.getElementById("brand-startup")).toBeVisible();
  expect(document.getElementById("brand-startup-image")).toBeNull();
});

it.each(["platform", "client"])("%s keeps the startup fallback until custom artwork is ready", async (app) => {
  const runtime = readFileSync(`../${app}/public/assets/bisheng/brand-runtime.js`, "utf8");
  const loading = { icon: { url: "/slow.svg" }, animation: "" };
  const fetch = vi.fn(async () => ({ ok: true, json: async () => ({ data: { loading } }) }));
  const host = {
    fetch,
    localStorage: { getItem: () => null, setItem: vi.fn() },
    BRAND_CONFIG: window.BRAND_CONFIG,
    __BRAND_CONFIG_READY__: undefined as Promise<unknown> | undefined,
  };
  document.body.innerHTML = '<svg id="brand-startup"></svg>';
  runInNewContext(runtime, { window: host, document, fetch, URL, navigator });
  await host.__BRAND_CONFIG_READY__;
  const fallback = document.getElementById("brand-startup");
  const image = document.getElementById("brand-startup-image");
  expect(fallback).toBeVisible();
  expect(image).not.toBeVisible();
  image?.dispatchEvent(new Event("load"));
  expect(fallback).not.toBeVisible();
  expect(image).toBeVisible();
});
