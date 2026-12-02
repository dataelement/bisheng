/**
 * The Wiki page detail column is 258px wide, which is fine for skimming and bad
 * for reading. It can take over the screen like the graph's own fullscreen, so
 * these tests pin the toggle, the keyboard exit, and that nothing renders a
 * fullscreen control before a page is open.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { readWikiGraph, readWikiPage, readWikiStatus } from "~/api/knowledgeProviderWiki";
import { ProviderWikiView } from "./ProviderWikiPage";

jest.mock("~/api/knowledgeProviderWiki", () => ({
  readWikiStatus: jest.fn(),
  readWikiGraph: jest.fn(),
  readWikiPage: jest.fn(),
  searchWiki: jest.fn(),
}));
// react-markdown is ESM-only; jest cannot parse it, and this test is about the
// panel chrome rather than the renderer.
jest.mock("react-markdown", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: "7", role: "super_admin", tenant_id: 60 } }),
}));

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
  slug: "entity/a",
  title: "Page A",
  page_type: "entity",
  summary: "A short summary",
  content: "The full page body.",
  in_links: [],
  out_links: [],
  sources: [],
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

async function openPage() {
  renderView();
  fireEvent.click(await screen.findByRole("button", { name: "Page A" }));
  await screen.findByText("The full page body.");
}

beforeEach(() => {
  jest.mocked(readWikiStatus).mockResolvedValue({ state: "ready", generation: 1, tenant: "t1" } as never);
  jest.mocked(readWikiGraph).mockResolvedValue(graph as never);
  jest.mocked(readWikiPage).mockResolvedValue(page as never);
  // The panel width is a two-column pixel value; keep the viewport wide so the
  // resize handle and the split layout are the ones under test.
  window.matchMedia = jest.fn().mockReturnValue({
    matches: true, addEventListener: jest.fn(), removeEventListener: jest.fn(),
  }) as never;
});
afterEach(() => jest.clearAllMocks());

describe("wiki detail fullscreen", () => {
  it("offers no fullscreen control before a page is open", async () => {
    renderView();
    await screen.findByText("com_knowledge.wiki.select_hint");
    expect(screen.queryByRole("button", { name: "com_knowledge.wiki.detail_fullscreen" })).toBeNull();
  });

  it("expands the detail panel over the whole screen and collapses it again", async () => {
    await openPage();
    const toggle = screen.getByRole("button", { name: "com_knowledge.wiki.detail_fullscreen" });
    expect(toggle).toHaveAttribute("aria-pressed", "false");
    expect(document.querySelector("aside")?.className).not.toContain("fixed");

    fireEvent.click(toggle);

    // Fixed + inset-0 is what makes it cover the viewport; the graph's own
    // fullscreen uses the same treatment.
    const aside = document.querySelector("aside");
    expect(aside?.className).toContain("fixed");
    expect(aside?.className).toContain("inset-0");
    expect(screen.getByRole("button", { name: "com_knowledge.wiki.detail_exit_fullscreen" }))
      .toHaveAttribute("aria-pressed", "true");
    // The page keeps rendering inside the overlay instead of being swapped out.
    expect(screen.getByText("The full page body.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "com_knowledge.wiki.detail_exit_fullscreen" }));
    expect(document.querySelector("aside")?.className).not.toContain("fixed");
  });

  it("leaves fullscreen on Escape", async () => {
    await openPage();
    fireEvent.click(screen.getByRole("button", { name: "com_knowledge.wiki.detail_fullscreen" }));
    expect(document.querySelector("aside")?.className).toContain("fixed");

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(document.querySelector("aside")?.className).not.toContain("fixed"));
  });
});
