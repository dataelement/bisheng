/**
 * The detail column sits in a two-column grid. Dragging the separator must
 * change the grid template, not just the panel's own width, otherwise the graph
 * column would not give up any space.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { readWikiGraph, readWikiPage, readWikiStatus } from "~/api/knowledgeProviderWiki";
import { DEFAULT_DETAIL_WIDTH } from "./useWikiDetailWidth";
import { ProviderWikiView } from "./ProviderWikiPage";

jest.mock("~/api/knowledgeProviderWiki", () => ({
  readWikiStatus: jest.fn(),
  readWikiGraph: jest.fn(),
  readWikiPage: jest.fn(),
  searchWiki: jest.fn(),
}));
jest.mock("react-markdown", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: "7", role: "super_admin", tenant_id: 60 } }),
}));

const setViewport = (wide: boolean) => {
  window.matchMedia = jest.fn().mockReturnValue({
    matches: wide, addEventListener: jest.fn(), removeEventListener: jest.fn(),
  }) as never;
};

// jsdom has no ResizeObserver, and the graph stage sizes its SVG from one.
beforeAll(() => {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class {
    constructor(private readonly callback: ResizeObserverCallback) {}
    observe() {
      this.callback(
        [{ contentRect: { width: 800, height: 540 } } as ResizeObserverEntry],
        this as unknown as ResizeObserver,
      );
    }
    unobserve() {}
    disconnect() {}
  };
});

const graph = {
  nodes: [{ slug: "entity/a", title: "Page A", page_type: "entity", link_count: 1 }],
  edges: [],
  meta: { mode: "overview" as const, total: 1, returned: 1, truncated: false },
};
const page = {
  slug: "entity/a", title: "Page A", page_type: "entity", summary: "s",
  content: "Body", in_links: [], out_links: [], sources: [],
};

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <ProviderWikiView spaceId="20" spaceName="Space" tenant="t1" onClose={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const grid = () => document.querySelector(".grid") as HTMLElement;

beforeEach(() => {
  localStorage.clear();
  jest.mocked(readWikiStatus).mockResolvedValue({ state: "ready", generation: 1, tenant: "t1" } as never);
  jest.mocked(readWikiGraph).mockResolvedValue(graph as never);
  jest.mocked(readWikiPage).mockResolvedValue(page as never);
});
afterEach(() => jest.clearAllMocks());

describe("wiki detail resize", () => {
  it("exposes a vertical separator on a wide viewport", async () => {
    setViewport(true);
    renderView();
    const handle = await screen.findByRole("separator");
    expect(handle).toHaveAttribute("aria-orientation", "vertical");
    expect(handle).toHaveAttribute("aria-valuenow", String(DEFAULT_DETAIL_WIDTH));
    expect(grid().style.gridTemplateColumns).toContain(`${DEFAULT_DETAIL_WIDTH}px`);
  });

  it("widens the column when the separator is dragged left", async () => {
    setViewport(true);
    renderView();
    const handle = await screen.findByRole("separator");

    fireEvent.mouseDown(handle, { button: 0, clientX: 900 });
    act(() => {
      document.dispatchEvent(new MouseEvent("mousemove", { clientX: 780, bubbles: true }));
    });

    await waitFor(() => expect(grid().style.gridTemplateColumns)
      .toContain(`${DEFAULT_DETAIL_WIDTH + 120}px`));
  });

  it("persists the chosen width so a reload keeps it", async () => {
    setViewport(true);
    renderView();
    fireEvent.mouseDown(await screen.findByRole("separator"), { button: 0, clientX: 900 });
    act(() => {
      document.dispatchEvent(new MouseEvent("mousemove", { clientX: 850, bubbles: true }));
    });
    act(() => {
      document.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
    });
    expect(localStorage.getItem("wiki-detail-width")).toBe(String(DEFAULT_DETAIL_WIDTH + 50));
  });

  it("hides the separator on a narrow viewport, where the columns stack", async () => {
    setViewport(false);
    renderView();
    await screen.findByText(/graph_count/);
    expect(screen.queryByRole("separator")).toBeNull();
    expect(grid().style.gridTemplateColumns).toBe("");
  });

  it("resizes from the keyboard", async () => {
    setViewport(true);
    renderView();
    const handle = await screen.findByRole("separator");

    fireEvent.keyDown(handle, { key: "ArrowLeft" });
    await waitFor(() => expect(grid().style.gridTemplateColumns).toContain(`${DEFAULT_DETAIL_WIDTH + 16}px`));

    fireEvent.keyDown(handle, { key: "ArrowRight" });
    await waitFor(() => expect(grid().style.gridTemplateColumns).toContain(`${DEFAULT_DETAIL_WIDTH}px`));
  });
});
