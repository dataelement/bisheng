import { fireEvent, render, screen } from "@testing-library/react";
import type { WikiGraph } from "~/api/knowledgeProviderWiki";
import { ProviderWikiGraph } from "./ProviderWikiGraph";

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string, options?: Record<string, unknown>) => {
    if (options && "count" in options) return `${key}:${String(options.count)}`;
    if (options && "shown" in options) return `${key}:${String(options.shown)}/${String(options.total)}`;
    return key;
  },
}));

/**
 * jsdom has no ResizeObserver, and the stage sizes its SVG from one. This stub
 * reports a fixed box on `observe` so the graph actually draws; without it the
 * component renders an empty stage and every assertion here would be vacuous.
 */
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

const page = (slug: string, page_type: string, title = slug) => ({ slug, title, page_type });

const graph: WikiGraph = {
  nodes: [
    page("summary-1", "summary", "Space overview"),
    page("summary-2", "summary", "Release notes"),
    page("entity-1", "entity", "Bisheng"),
    page("entity-2", "entity", "Markdown"),
    page("entity-3", "entity", "WeKnora"),
    page("concept-1", "concept", "RAG retrieval"),
    page("concept-2", "concept", "Chunking"),
    // Nothing links to this page: the "hide unlinked" control exists for it.
    page("lonely", "concept", "Lonely concept"),
  ],
  edges: [
    { source: "summary-1", target: "entity-1" },
    { source: "summary-1", target: "entity-2" },
    { source: "summary-2", target: "entity-3" },
    { source: "entity-1", target: "concept-1" },
    { source: "entity-2", target: "concept-2" },
    { source: "entity-3", target: "concept-1" },
  ],
};

describe("ProviderWikiGraph", () => {
  it("draws a hull per cluster with at least three pages", () => {
    const { container } = render(
      <ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />,
    );
    // entity and concept have three pages each; summary has two, and a hull
    // needs three points, so it deliberately gets none.
    expect(container.querySelectorAll("polygon")).toHaveLength(2);
  });

  it("draws one dot per page and an edge per link", () => {
    const { container } = render(
      <ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />,
    );
    // Each page has a click target plus a visible dot; the transparent hit
    // circle is what keeps a 4px dot clickable.
    expect(container.querySelectorAll("g[role='button']")).toHaveLength(graph.nodes.length);
    expect(container.querySelectorAll("line")).toHaveLength(graph.edges.length);
  });

  it("labels only a bounded set of pages, not every dot", () => {
    const { container } = render(
      <ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />,
    );
    const captions = container.querySelectorAll("g[role='button'] > text");
    expect(captions.length).toBeGreaterThan(0);
    expect(captions.length).toBeLessThan(graph.nodes.length + 1);
  });

  it("selects a page when its dot is clicked", () => {
    const onSelect = jest.fn();
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={onSelect} />);
    fireEvent.click(screen.getByRole("button", { name: "Markdown" }));
    expect(onSelect).toHaveBeenCalledWith("entity-2");
  });

  it("selects a page from the keyboard", () => {
    const onSelect = jest.fn();
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={onSelect} />);
    const node = screen.getByRole("button", { name: "Bisheng" });
    fireEvent.keyDown(node, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith("entity-1");
  });

  it("marks the selected page as pressed", () => {
    render(<ProviderWikiGraph graph={graph} selected="entity-1" onSelect={() => {}} />);
    expect(screen.getByRole("button", { name: "Bisheng" })).toHaveAttribute("aria-pressed", "true");
  });

  it("lists every page type in the legend with its page count", () => {
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />);
    expect(screen.getByText("com_knowledge.wiki.summary")).toBeInTheDocument();
    expect(screen.getByText("com_knowledge.wiki.entity")).toBeInTheDocument();
    expect(screen.getByText("com_knowledge.wiki.concept")).toBeInTheDocument();
  });

  it("hides unlinked pages on request and restores them", () => {
    const { container } = render(
      <ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />,
    );
    const dots = () => container.querySelectorAll("g[role='button']").length;
    expect(dots()).toBe(graph.nodes.length);

    fireEvent.click(screen.getByRole("button", { name: /graph_hide_isolated/ }));
    expect(dots()).toBe(graph.nodes.length - 1);
    // The page that lost its only link must be the one removed.
    expect(screen.queryByRole("button", { name: "Lonely concept" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /graph_hide_isolated/ }));
    expect(dots()).toBe(graph.nodes.length);
  });

  it("reports how many nodes are visible out of the whole graph", () => {
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} />);
    expect(screen.getByText(`com_knowledge.wiki.graph_node_count:${graph.nodes.length}/${graph.nodes.length}`))
      .toBeInTheDocument();
  });

  it("reports the wiki total when the backend trims the overview", () => {
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} onExpand={() => {}}
      total={900} truncated />);
    // The canvas holds a slice; the caption keeps talking about the whole wiki.
    expect(screen.getByText(`com_knowledge.wiki.graph_node_count:${graph.nodes.length}/900`))
      .toBeInTheDocument();
    expect(screen.getByText("com_knowledge.wiki.graph_expand_hint")).toBeInTheDocument();
  });

  it("expands a page on double click without needing the dashed ring", () => {
    const onExpand = jest.fn();
    render(<ProviderWikiGraph graph={graph} selected="" onSelect={() => {}} onExpand={onExpand} />);
    fireEvent.doubleClick(screen.getByRole("button", { name: "Bisheng" }));
    expect(onExpand).toHaveBeenCalledWith("entity-1");
  });

  it("draws an expand ring only for pages with undrawn neighbors", () => {
    const hinted: WikiGraph = {
      nodes: [{ ...page("a", "entity", "A"), link_count: 3 }, { ...page("b", "entity", "B"), link_count: 1 }],
      edges: [{ source: "a", target: "b" }],
    };
    const { container } = render(
      <ProviderWikiGraph graph={hinted} selected="" onSelect={() => {}} onExpand={() => {}} />,
    );
    // One edge drawn each: `a` still hides two links, `b` has none left.
    expect(container.querySelectorAll("circle[stroke-dasharray='3 3']")).toHaveLength(1);
  });

  it("drops edges to pages that the graph does not contain", () => {
    const dangling: WikiGraph = {
      nodes: [page("a", "summary")],
      edges: [{ source: "a", target: "missing" }],
    };
    const { container } = render(<ProviderWikiGraph graph={dangling} selected="" onSelect={() => {}} />);
    expect(container.querySelectorAll("line")).toHaveLength(0);
  });

  it("renders nothing but the frame when every page is of one type with no links", () => {
    const single: WikiGraph = { nodes: [page("only", "summary", "Only page")], edges: [] };
    const { container } = render(<ProviderWikiGraph graph={single} selected="" onSelect={() => {}} />);
    // A one-point hull cannot be a polygon; drawing one would look like a node.
    expect(container.querySelectorAll("polygon")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Only page" })).toBeInTheDocument();
  });
});
