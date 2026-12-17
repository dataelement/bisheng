import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Button, Select } from "@bisheng/ui";
import { LoadingIcon, LOADING_PRESET } from ".";
import { LoadingState, PageLoadingBoundary } from "./LoadingState";
import { PlatformLoadingProvider } from "./PlatformLoadingProvider";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

const originalBrand = window.BRAND_CONFIG;
afterEach(() => {
  cleanup();
  window.BRAND_CONFIG = originalBrand;
});

it("uses the configured loading asset without visible loading text", () => {
  window.BRAND_CONFIG = {
    ...originalBrand,
    URLLoadingIcon: "https://assets.test/custom-loading.svg",
    loadingAnimation: "animate-pulse",
  };
  render(<LoadingState size="page" label="loading-documents" />);
  const status = screen.getByRole("status", { name: "loading-documents" });
  expect(status).toHaveAttribute("aria-busy", "true");
  expect(status).toHaveTextContent("");
  const asset = status.querySelector("img");
  expect(asset).toHaveAttribute("src", "https://assets.test/custom-loading.svg");
  expect(asset).toHaveClass("size-20", "max-w-none", "animate-pulse");
});

it("keeps standard indicators on controls, list rows and button actions", () => {
  window.BRAND_CONFIG = { URLLoadingIcon: "https://assets.test/brand.svg" };
  render(
    <PlatformLoadingProvider>
      <Button loading>save</Button>
      <Select options={[]} loading open loadingText="loading-options" aria-label="models" />
      <LoadingState size="inline" label="row" />
      <LoadingState branded={false} label="control" />
    </PlatformLoadingProvider>,
  );
  expect(screen.getByRole("button", { name: "save" }).querySelector("svg")).not.toBeNull();
  expect(screen.getByText("loading-options")).toBeVisible();
  for (const name of ["", "row", "control"]) {
    expect(screen.getByRole("status", { name }).querySelector("svg")).not.toBeNull();
  }
  expect(document.querySelector("img")).toBeNull();
});

it("previews unsaved choices independently and falls back when a custom asset fails", () => {
  window.BRAND_CONFIG = { URLLoadingIcon: "https://assets.test/old.svg" };
  const { container, rerender } = render(<LoadingIcon config={{ URLLoadingIcon: "", loadingAnimation: "animate-spin" }} />);
  expect(container.querySelector(".bs-tick-spinner")).not.toHaveClass("animate-spin");
  rerender(<LoadingIcon config={{ URLLoadingIcon: LOADING_PRESET, loadingAnimation: "animate-bounce" }} />);
  expect(container.querySelector("img")).toHaveAttribute("src", LOADING_PRESET);
  expect(container.querySelector("img")).not.toHaveClass("animate-bounce");
  const url = "https://assets.test/assets/bisheng/loading.svg";
  rerender(<LoadingIcon config={{ URLLoadingIcon: url, loading: { animation: "animate-pulse" } }} />);
  expect(container.querySelector("img")).toHaveClass("animate-pulse");
  fireEvent.error(container.querySelector("img")!);
  expect(container.querySelector(".bs-tick-spinner")).not.toBeNull();
});

it("retains one page indicator across route, scope and data placeholders and releases on error", () => {
  window.BRAND_CONFIG = { URLLoadingIcon: "/custom.svg" };
  const view = (stage: string) => (
    <PageLoadingBoundary>
      <LoadingState key={stage} size="page" label={stage} />
      {stage === "scope" && <LoadingState size="page" label="data" />}
    </PageLoadingBoundary>
  );
  const { container, rerender } = render(view("route"));
  const first = container.querySelector("img");
  expect(first).toHaveClass("size-20");
  for (const stage of ["scope", "data"]) {
    rerender(view(stage));
    expect(container.querySelectorAll("img")).toHaveLength(1);
    expect(container.querySelector("img")).toBe(first);
  }
  rerender(<PageLoadingBoundary><div role="alert">failed</div></PageLoadingBoundary>);
  expect(container.querySelector("img")).toBeNull();
  expect(screen.getByRole("alert")).toBeVisible();
});

it("keeps panel and row feedback local even when the page has a loading boundary", () => {
  window.BRAND_CONFIG = { URLLoadingIcon: "/custom.svg" };
  const { container } = render(
    <PageLoadingBoundary>
      <LoadingState size="panel" label="panel" />
      <LoadingState size="inline" label="row" />
    </PageLoadingBoundary>,
  );
  expect(container.querySelectorAll("img")).toHaveLength(1);
  expect(screen.getByRole("status", { name: "panel" }).querySelector("img")).toHaveClass("size-10");
  expect(screen.getByRole("status", { name: "row" }).querySelector("svg")).not.toBeNull();
});
