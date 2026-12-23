import { refreshNavigation } from "./refreshNavigation";
import { knowledgeQueryKeys } from "@/controllers/hooks/knowledge";
import { InfiniteQueryObserver, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  KnowledgeSpaceSidebar,
  type KnowledgeSpaceSidebarProps,
} from "./KnowledgeSpaceSidebar";

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  children: vi.fn(),
  parents: vi.fn(),
  error: vi.fn(),
  copies: vi.fn(),
}));
vi.mock("../hooks/useSpaceActions", () => ({
  useSpaceActions: () => ({ load: vi.fn(), render: () => null, dialogs: null }),
}));
vi.mock("@/controllers/API/knowledgeCopy", () => ({
  listOwnedSpaceCopies: mocks.copies,
}));
vi.mock("@/controllers/request", () => ({
  default: { get: mocks.get, post: mocks.post },
  showApiError: mocks.error,
}));
vi.mock("@/controllers/API/knowledgeSpace", () => ({
  knowledgeSpaceApi: {
    listChildren: mocks.children,
    listAdminSpaces: (query: object) =>
      mocks.get("/api/v1/knowledge/space/admin/list", { params: query }),
    listVisibleSpaces: (query: object) =>
      mocks.get("/api/v1/knowledge/space/list", { params: query }),
  },
}));
vi.mock("@/controllers/API/knowledgeFiles", () => ({
  knowledgeFilesApi: { listSpaceFolderParents: mocks.parents },
}));
vi.mock("@/controllers/hooks/knowledge", () => ({
  knowledgeQueryKeys: {
    scope: (scope: {
      identityKey: string;
      tenantId: number;
      managementTenantId: number | null;
      view: string;
    }) => [
      "f118-knowledge",
      scope.identityKey,
      scope.tenantId,
      scope.managementTenantId,
      scope.view,
    ],
    space: (
      scope: {
        identityKey: string;
        tenantId: number;
        managementTenantId: number | null;
        view: string;
      },
      id: number,
    ) => [
      "f118-knowledge",
      scope.identityKey,
      scope.tenantId,
      scope.managementTenantId,
      scope.view,
      "space",
      id,
    ],
  },
}));

const scope = {
  identityKey: "user:2",
  tenantId: 60,
  managementTenantId: 60,
  view: "ordinary" as const,
};
const page = (
  data: {
    id: number;
    knowledge_id: number;
    file_name: string;
    file_type: number;
  }[],
  hasMore = false,
  cursor: string | null = null,
) => ({ data, page_size: 100, has_more: hasMore, next_cursor: cursor });
const folder = (id: number, name: string) => ({
  id,
  knowledge_id: 7,
  file_name: name,
  file_type: 0,
});
const clients: QueryClient[] = [];
function setup(extra: Partial<KnowledgeSpaceSidebarProps> = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  clients.push(client);
  const props = { scope, canCopy: true, onSelect: vi.fn(), ...extra };
  const draw = (next = props) => (
    <QueryClientProvider client={client}>
      <KnowledgeSpaceSidebar {...next} />
    </QueryClientProvider>
  );
  return { props, draw, client };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.copies.mockResolvedValue([]);
  mocks.get.mockImplementation((url: string) =>
    Promise.resolve(
      url.endsWith("/mine")
        ? [{ id: 7, name: "My space", is_pinned: false }]
        : [],
    ),
  );
  mocks.post.mockResolvedValue(true);
  mocks.children.mockResolvedValue(page([]));
  mocks.parents.mockResolvedValue([]);
});
afterEach(() => {
  vi.unstubAllGlobals();
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
});

it("discovers unfinished copies after refresh and keeps their contents closed", async () => {
  mocks.copies.mockResolvedValue([
    {
      id: 88,
      name: "New copy",
      user_id: 2,
      state: 0,
      job_id: "copy-job",
      job_state: "accepted",
      phase: "initializing",
      total_count: 10,
      succeeded_count: 0,
      failed_count: 0,
    },
  ]);
  const f = setup();
  render(f.draw());
  fireEvent.click(await screen.findByRole("button", { name: /New copy/ }));
  expect(f.props.onSelect).toHaveBeenCalledWith(88, null);
  expect(
    screen
      .getAllByRole("status")
      .some((node) => node.textContent === "space_copy_ui.in_progress"),
  ).toBe(true);
  expect(
    screen.queryByRole("button", { name: "sidebar.expand New copy" }),
  ).toBeNull();
  expect(mocks.children).not.toHaveBeenCalled();
  mocks.copies.mockResolvedValue([
    {
      id: 88,
      name: "New copy",
      user_id: 2,
      state: 0,
      job_id: "copy-job",
      job_state: "failed",
      phase: "failed",
      total_count: 10,
      succeeded_count: 0,
      failed_count: 10,
    },
  ]);
  await act(() =>
    f.client.invalidateQueries({
      queryKey: ["f118-knowledge", "user:2", 60, 60, "ordinary", "copy-tasks"],
    }),
  );
  await waitFor(() =>
    expect(
      screen
        .getAllByRole("status")
        .some((node) => node.textContent === "space_copy_ui.failed"),
    ).toBe(true),
  );
});

it("preserves the three groups and only loads folders when their space is expanded", async () => {
  mocks.children.mockResolvedValueOnce(
    page([
      folder(9, "Root folder"),
      { ...folder(10, "Not a folder"), file_type: 1 },
    ]),
  );
  const f = setup();
  render(f.draw());
  await screen.findByRole("button", { name: "My space" });
  expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/department", {
    params: { order_by: "update_time", page: 1, page_size: 200 },
  });
  expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/joined", {
    params: { order_by: "update_time", page: 1, page_size: 200 },
  });
  expect(mocks.children).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole("button", { name: "sidebar.expand My space" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "Root folder" }));
  expect(f.props.onSelect).toHaveBeenCalledWith(7, 9);
  expect(mocks.children).toHaveBeenCalledExactlyOnceWith(7, {
    parent_id: null,
    file_type: 0,
    page_size: 100,
  });
  expect(screen.queryByText("Not a folder")).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "sidebar.expand Root folder" }),
  );
  await waitFor(() =>
    expect(mocks.children).toHaveBeenLastCalledWith(7, {
      parent_id: 9,
      file_type: 0,
      page_size: 100,
    }),
  );
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  expect(
    screen.getByRole("button", { name: "sidebar.collapse Root folder" }),
  ).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(
    screen.getByRole("button", { name: "sidebar.collapse Root folder" }),
  );
  expect(
    screen.getByRole("button", { name: "sidebar.expand Root folder" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByRole("button", { name: "Root folder" })).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "f118.create_space" }),
  ).toBeNull();
  expect(
    screen.queryByRole("combobox", { name: "fileStatusFilterLabel" }),
  ).toBeNull();
});

it("keeps the empty space disclosure after loading and allows collapsing it", async () => {
  const f = setup();
  render(f.draw());
  const disclosure = await screen.findByRole("button", {
    name: "sidebar.expand My space",
  });
  fireEvent.click(disclosure);
  await waitFor(() =>
    expect(mocks.children).toHaveBeenCalledExactlyOnceWith(7, {
      parent_id: null,
      file_type: 0,
      page_size: 100,
    }),
  );
  await waitFor(() => expect(screen.queryByRole("status")).toBeNull());
  expect(
    screen.getByRole("button", { name: "sidebar.collapse My space" }),
  ).toBe(disclosure);
  expect(disclosure).toHaveAttribute("aria-expanded", "true");
  expect(disclosure.querySelector("svg")).not.toBeNull();
  fireEvent.click(disclosure);
  expect(screen.getByRole("button", { name: "sidebar.expand My space" })).toBe(
    disclosure,
  );
  expect(disclosure).toHaveAttribute("aria-expanded", "false");
  expect(f.props.onSelect).not.toHaveBeenCalled();
});

it("advances an empty cursor page and does not truncate the folder tree", async () => {
  mocks.children
    .mockResolvedValueOnce(page([], true, "opaque/+=="))
    .mockResolvedValueOnce(page([folder(11, "Later folder")]));
  const f = setup();
  render(f.draw());
  fireEvent.click(
    await screen.findByRole("button", { name: "sidebar.expand My space" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "sidebar.more_folders" }),
  );
  await screen.findByRole("button", { name: "Later folder" });
  expect(mocks.children).toHaveBeenLastCalledWith(7, {
    parent_id: null,
    file_type: 0,
    page_size: 100,
    cursor: "opaque/+==",
  });
});

it("resizes the sidebar without losing expanded folders or fetching them again", async () => {
  mocks.children.mockResolvedValue(page([folder(9, "Root folder")]));
  const f = setup();
  render(f.draw());
  fireEvent.click(
    await screen.findByRole("button", { name: "sidebar.expand My space" }),
  );
  await screen.findByRole("button", { name: "Root folder" });
  const reads = mocks.children.mock.calls.length;
  const handle = screen.getByRole("separator", {
    name: "sidebar.resize_navigation",
  });
  const sidebar = screen.getByRole("complementary");
  try {
    fireEvent.keyDown(handle, { key: "Home" });
    expect(sidebar).toHaveStyle({ width: "200px" });
    expect(screen.getByRole("button", { name: "Root folder" })).toBeVisible();
    fireEvent.keyDown(handle, { key: "End" });
    expect(sidebar).toHaveStyle({ width: "480px" });
    expect(screen.getByRole("button", { name: "Root folder" })).toBeVisible();
  } finally {
    fireEvent.doubleClick(handle);
  }
  expect(sidebar).toHaveStyle({ width: "240px" });
  expect(mocks.children).toHaveBeenCalledTimes(reads);
});

it("selects without expanding and restores nested expansion when a group reopens", async () => {
  mocks.children.mockImplementation(
    (_space: number, query: { parent_id: number | null }) =>
      Promise.resolve(
        query.parent_id === null
          ? page([folder(9, "Root folder")])
          : page([folder(12, "Nested folder")]),
      ),
  );
  const f = setup();
  const view = render(f.draw());

  fireEvent.click(await screen.findByRole("button", { name: "My space" }));
  expect(f.props.onSelect).toHaveBeenCalledWith(7, null);
  view.rerender(f.draw({ ...f.props, spaceId: 7 }));
  expect(screen.getByRole("button", { name: "My space" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  expect(
    screen.getByRole("button", { name: "sidebar.expand My space" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(mocks.children).not.toHaveBeenCalled();

  fireEvent.click(
    screen.getByRole("button", { name: "sidebar.expand My space" }),
  );
  fireEvent.click(
    await screen.findByRole("button", { name: "sidebar.expand Root folder" }),
  );
  await screen.findByRole("button", { name: "Nested folder" });
  fireEvent.click(screen.getByRole("button", { name: "sidebar.created" }));
  expect(screen.queryByRole("button", { name: "Nested folder" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "sidebar.created" }));
  expect(
    await screen.findByRole("button", { name: "Nested folder" }),
  ).toBeVisible();
});

it("restores a deep-linked folder through paginated ancestors", async () => {
  mocks.parents.mockResolvedValue([
    { id: 9, file_name: "Root folder" },
    { id: 12, file_name: "Selected folder" },
  ]);
  mocks.children.mockImplementation(
    (_space: number, query: { parent_id: number | null; cursor?: string }) =>
      Promise.resolve(
        query.parent_id === null
          ? query.cursor
            ? page([folder(9, "Root folder")])
            : page([], true, "later")
          : query.parent_id === 9
            ? page([folder(12, "Selected folder")])
            : page([]),
      ),
  );
  const f = setup({ spaceId: 7, parentId: 12 });
  render(f.draw());
  const selected = await screen.findByRole("button", {
    name: "Selected folder",
  });
  expect(selected).toHaveAttribute("aria-current", "page");
  expect(
    screen.getByRole("button", { name: "sidebar.expand Selected folder" }),
  ).toHaveAttribute("aria-expanded", "false");
  expect(mocks.children).toHaveBeenCalledWith(7, {
    parent_id: null,
    file_type: 0,
    page_size: 100,
    cursor: "later",
  });
  expect(mocks.parents).toHaveBeenCalledWith(7, 12, expect.any(AbortSignal));
});

it("sorts only the selected group and pins through the existing API contract", async () => {
  const f = setup();
  render(f.draw());
  await screen.findByRole("button", { name: "My space" });
  fireEvent.keyDown(
    screen.getByRole("button", { name: "sidebar.sort sidebar.created" }),
    { key: "Enter" },
  );
  fireEvent.click(
    await screen.findByRole("menuitemcheckbox", { name: "sidebar.sort_name" }),
  );
  await waitFor(() =>
    expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/mine", {
      params: { order_by: "name", page: 1, page_size: 200 },
    }),
  );
  expect(mocks.get).not.toHaveBeenCalledWith("/api/v1/knowledge/space/joined", {
    params: { order_by: "name", page: 1, page_size: 200 },
  });
  fireEvent.keyDown(
    await screen.findByRole("button", { name: "more My space" }),
    { key: "Enter" },
  );
  mocks.get.mockClear();
  fireEvent.click(await screen.findByRole("menuitem", { name: "sidebar.pin" }));
  await waitFor(() =>
    expect(mocks.post).toHaveBeenCalledWith(
      "/api/v1/knowledge/space/7/set-pin",
      { is_pined: true },
    ),
  );
  await waitFor(() => expect(mocks.get.mock.calls.map(([url]) => url)).toEqual(["/api/v1/knowledge/space/mine"]));
});

it("retires a pending old tenant response and its create control on scope change", async () => {
  let resolveOld: (value: { id: number; name: string }[]) => void = () => {};
  const old = new Promise<{ id: number; name: string }[]>((resolve) => {
    resolveOld = resolve;
  });
  mocks.get.mockImplementation((url: string) =>
    url.endsWith("/mine") ? old : Promise.resolve([]),
  );
  const f = setup();
  const view = render(f.draw());
  await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(3));
  mocks.get.mockImplementation((url: string) =>
    Promise.resolve(
      url.endsWith("/mine") ? [{ id: 8, name: "New tenant" }] : [],
    ),
  );
  view.rerender(
    f.draw({
      ...f.props,
      canCopy: false,
      scope: { ...scope, tenantId: 202, managementTenantId: 202 },
    }),
  );
  await screen.findByRole("button", { name: "New tenant" });
  await act(async () => resolveOld([{ id: 7, name: "Old tenant" }]));
  expect(screen.queryByText("Old tenant")).toBeNull();
  expect(
    screen.queryByRole("button", { name: "f118.create_space" }),
  ).toBeNull();
});

it("shows a retry when folder loading fails and retains the expansion", async () => {
  mocks.children
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(page([folder(9, "Recovered folder")]));
  const f = setup();
  render(f.draw());
  fireEvent.click(
    await screen.findByRole("button", { name: "sidebar.expand My space" }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "retry" }));
  await screen.findByRole("button", { name: "Recovered folder" });
});

it("does not issue navigation reads without a concrete tenant scope", () => {
  const f = setup({ scope: { ...scope, tenantId: 0 } });
  render(f.draw());
  expect(screen.getByRole("status")).toHaveTextContent(
    "f118.scope_unavailable",
  );
  expect(mocks.get).not.toHaveBeenCalled();
  expect(mocks.parents).not.toHaveBeenCalled();
});

it("ignores a retired A response after switching A -> B -> A and filters another tenant's rows", async () => {
  let resolveOld: (value: { id: number; name: string }[]) => void = () => {};
  const old = new Promise<{ id: number; name: string }[]>((resolve) => {
    resolveOld = resolve;
  });
  mocks.get.mockImplementation((url: string) =>
    url.endsWith("/mine") ? old : Promise.resolve([]),
  );
  const f = setup();
  const view = render(f.draw());
  await waitFor(() => expect(mocks.get).toHaveBeenCalledTimes(3));
  mocks.get.mockImplementation((url: string) =>
    Promise.resolve(
      url.endsWith("/mine")
        ? [{ id: 8, name: "Tenant B", tenant_id: 202 }]
        : [],
    ),
  );
  view.rerender(
    f.draw({
      ...f.props,
      scope: { ...scope, tenantId: 202, managementTenantId: 202 },
    }),
  );
  await screen.findByRole("button", { name: "Tenant B" });
  mocks.get.mockImplementation((url: string) =>
    Promise.resolve(
      url.endsWith("/mine")
        ? [
            { id: 9, name: "New tenant A", tenant_id: 60 },
            { id: 8, name: "Wrong tenant", tenant_id: 202 },
          ]
        : [],
    ),
  );
  view.rerender(f.draw());
  await screen.findByRole("button", { name: "New tenant A" });
  await act(async () => resolveOld([{ id: 7, name: "Retired tenant A" }]));
  expect(screen.queryByText("Retired tenant A")).toBeNull();
  expect(screen.queryByText("Wrong tenant")).toBeNull();
});

it("stops automatic deep-link paging after a failure and retries the same opaque cursor", async () => {
  mocks.parents.mockResolvedValue([{ id: 12, file_name: "Selected folder" }]);
  mocks.children
    .mockResolvedValueOnce(page([], true, "later/+=="))
    .mockRejectedValueOnce(new Error("next page offline"))
    .mockResolvedValueOnce(page([folder(12, "Selected folder")]))
    .mockResolvedValue(page([]));
  const f = setup({ spaceId: 7, parentId: 12 });
  render(f.draw());
  const retry = await screen.findByRole("button", { name: "retry" });
  expect(mocks.children).toHaveBeenCalledTimes(2);
  fireEvent.click(retry);
  await screen.findByRole("button", { name: "Selected folder" });
  expect(mocks.children).toHaveBeenNthCalledWith(3, 7, {
    parent_id: null,
    file_type: 0,
    page_size: 100,
    cursor: "later/+==",
  });
});

function observeSpaceEnd() {
  let intersect: () => void;
  vi.stubGlobal("IntersectionObserver", class {
    constructor(private callback: IntersectionObserverCallback) {}
    observe(target: Element) {
      if (target.parentElement?.tagName === "LI") intersect = () => this.callback(
        [{ isIntersecting: true, target } as IntersectionObserverEntry],
        this as unknown as IntersectionObserver,
      );
    }
    disconnect() {}
    unobserve() {}
  });
  return () => act(() => intersect());
}

it("shows three immediate skeletons and shortcuts to joined without losing the earlier groups", async () => {
  mocks.get.mockImplementation(async (url: string) => ({
    data: [{ id: url.endsWith("/department") ? 1 : url.endsWith("/mine") ? 2 : 3, name: url.split("/").pop() }],
    total: 1,
  }));
  render(setup().draw());
  const skeletons = screen.getAllByRole("status", { name: "sidebar.loading" });
  expect(skeletons).toHaveLength(3);
  for (const skeleton of skeletons) expect(skeleton.children).toHaveLength(3);
  await screen.findByTitle("joined");
  const nav = screen.getByRole("navigation", { name: "sidebar.navigation" });
  const last = screen.getByRole("button", { name: "sidebar.joined" });
  const header = last.closest("[data-tree-group-header]")!;
  header.previousElementSibling!.getBoundingClientRect = () => ({ top: 700 }) as DOMRect;
  nav.scrollTop = 120;
  fireEvent.click(last);
  expect(nav.scrollTop).toBe(0);
  expect(screen.queryByTitle("department")).toBeNull();
  expect(screen.queryByTitle("mine")).toBeNull();
  expect(screen.getByTitle("joined")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "sidebar.department" }));
  expect(nav.scrollTop).toBe(120);
  expect(screen.getByTitle("department")).toBeVisible();
  expect(mocks.get).toHaveBeenCalledTimes(3);
});

it.each([true, false])("appends joined in 200-row batches (legacy=%s)", async (legacy) => {
  const intersect = observeSpaceEnd();
  const rows = Array.from({ length: 201 }, (_, i) => ({ id: i + 1, name: `Joined ${i + 1}` }));
  mocks.get.mockImplementation(async (url, { params }) => {
    if (!url.endsWith("/joined")) return { data: [], total: 0 };
    const offset = (params.page - 1) * params.page_size;
    return legacy ? rows : { data: rows.slice(offset, offset + params.page_size), total: rows.length };
  });
  render(setup().draw());
  await screen.findByTitle("Joined 200", {}, { timeout: 4000 });
  expect(screen.queryByTitle("Joined 201")).toBeNull();
  intersect();
  await screen.findByTitle("Joined 201", {}, { timeout: 4000 });
  expect(mocks.get).toHaveBeenCalledTimes(legacy ? 3 : 4);
  if (!legacy) expect(mocks.get).toHaveBeenLastCalledWith("/api/v1/knowledge/space/joined", {
    params: { page: 2, page_size: 200, order_by: "update_time" },
  });
}, 10000);

it("loads 201 department and 200 personal spaces without extra pages or moving the loading row", async () => {
  const intersect = observeSpaceEnd();
  let finish!: () => void;
  const pending = new Promise<void>((resolve) => { finish = resolve; });
  mocks.get.mockImplementation(async (_url, { params }) => {
    const { space_kind, page, page_size } = params;
    const total = space_kind === "department" ? 201 : 200;
    if (page === 2) await pending;
    const offset = (page - 1) * page_size;
    const data = Array.from({ length: Math.min(page_size, total - offset) }, (_, i) => ({
      id: offset + i + (space_kind === "department" ? 1 : 202),
      name: `${space_kind} ${offset + i + 1}`,
      space_kind,
    }));
    return { data, total };
  });
  const { container } = render(setup({ scope: { ...scope, view: "admin" } }).draw());
  await screen.findByTitle("department 200");
  const end = container.querySelector("[data-tree-group] ul > li:last-child > span.h-px")?.parentElement;
  intersect();
  expect(screen.queryByLabelText("sidebar.loading")).toBeNull();
  const skeleton = await screen.findByLabelText("sidebar.loading");
  expect(skeleton.closest("li")).toBe(end);
  expect(skeleton.children).toHaveLength(3);
  expect(container.querySelectorAll("[data-tree-row]")).toHaveLength(200);
  expect(mocks.get).toHaveBeenCalledTimes(2);
  finish();
  await screen.findByTitle("normal 200", {}, { timeout: 4000 });
  expect(container.querySelectorAll("[data-tree-row]")).toHaveLength(401);
  expect(screen.queryByLabelText("sidebar.loading")).toBeNull();
  expect(mocks.get.mock.calls.map(([, { params }]) => [params.space_kind, params.page])).toEqual([
    ["department", 1], ["department", 2], ["normal", 1],
  ]);
}, 10000);

it("shows both three-row skeletons immediately without prefetching personal spaces", async () => {
  let finish!: (value: object) => void;
  mocks.get.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  mocks.get.mockResolvedValue({ data: [{ id: 2, name: "Personal", space_kind: "normal" }], total: 1 });
  render(setup({ scope: { ...scope, view: "admin" } }).draw());
  const placeholders = screen.getAllByRole("status", { name: "sidebar.loading" });
  expect(placeholders).toHaveLength(2);
  for (const placeholder of placeholders) expect(placeholder.children).toHaveLength(3);
  expect(mocks.get).toHaveBeenCalledTimes(1);
  finish({ data: [{ id: 1, name: "Department", space_kind: "department" }], total: 1 });
  await screen.findByTitle("Personal");
  expect(screen.getByTitle("Department")).toBeVisible();
  expect(screen.queryByRole("status", { name: "sidebar.loading" })).toBeNull();
  expect(mocks.get).toHaveBeenCalledTimes(2);
});

it("pauses department paging when collapsed and resumes before showing personal", async () => {
  const intersect = observeSpaceEnd();
  mocks.get.mockImplementation(async (_url, { params }) => {
    if (params.space_kind === "normal") return {
      data: [{ id: 8, name: "Personal", space_kind: "normal" }], total: 1,
    };
    return {
      data: [{ id: params.page, name: `Department ${params.page}`, space_kind: "department" }],
      total: 201,
    };
  });
  const f = setup({ scope: { ...scope, view: "admin" as const } });
  render(f.draw());
  await screen.findByRole("button", { name: "Department 1" });
  expect(screen.getByRole("button", { name: "sidebar.personal" })).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByRole("button", { name: "sidebar.more_spaces" })).toBeNull();
  expect(mocks.get).toHaveBeenCalledTimes(1);
  const viewport = screen.getByRole("navigation", { name: "sidebar.navigation" });
  viewport.scrollTop = 345;
  fireEvent.click(screen.getByRole("button", { name: "sidebar.personal" }));
  await screen.findByRole("button", { name: "Personal" });
  intersect();
  expect(mocks.get).toHaveBeenCalledTimes(2);
  expect(viewport.scrollTop).toBe(0);
  fireEvent.click(screen.getByRole("button", { name: "sidebar.department" }));
  expect(viewport.scrollTop).toBe(345);
  expect(screen.getByRole("button", { name: "sidebar.personal" })).toHaveAttribute("aria-expanded", "false");
  intersect();
  await screen.findByRole("button", { name: "Department 2" });
  expect(screen.getByRole("button", { name: "Personal" })).toBeVisible();
  expect(mocks.get).toHaveBeenCalledTimes(3);
  expect(mocks.get).toHaveBeenLastCalledWith(
    "/api/v1/knowledge/space/admin/list",
    { params: { page: 2, page_size: 200, space_kind: "department" } },
  );
});

it("toggles a group by its label and shortcuts from a bottom pin", async () => {
  mocks.get.mockImplementation(async (_url, { params }) => ({
    data: [{ id: params.space_kind === "department" ? 1 : 2, name: params.space_kind, space_kind: params.space_kind }],
    total: 1,
  }));
  render(setup({ scope: { ...scope, view: "admin" } }).draw());
  await screen.findByTitle("normal");
  const nav = screen.getByRole("navigation", { name: "sidebar.navigation" });
  const personal = screen.getByRole("button", { name: "sidebar.personal" });
  const department = screen.getByRole("button", { name: "sidebar.department" });
  fireEvent.click(screen.getByText("sidebar.personal"));
  expect(personal).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByTitle("normal")).toBeNull();
  expect(screen.getByTitle("department")).toBeVisible();
  fireEvent.click(screen.getByText("sidebar.department"));
  expect(department).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(department);
  const header = personal.closest<HTMLElement>("[data-tree-group-header]")!;
  header.previousElementSibling!.getBoundingClientRect = () => ({ top: 400 }) as DOMRect;
  nav.scrollTop = 100;
  fireEvent.click(personal);
  expect(nav.scrollTop).toBe(0);
  expect(screen.queryByTitle("department")).toBeNull();
  expect(screen.getByTitle("normal")).toBeVisible();
  fireEvent.click(department);
  expect(screen.getByTitle("department")).toBeVisible();
  expect(mocks.get).toHaveBeenCalledTimes(2);
});

it("stops when both groups are folded and retries just the failed personal page", async () => {
  const intersect = observeSpaceEnd();
  let attempts = 0;
  mocks.get.mockImplementation(async (_url, { params }) => {
    if (params.space_kind === "department") return { data: [], total: 0 };
    if (params.page === 2 && ++attempts === 1) throw new Error("offline");
    return {
      data: [{ id: params.page, name: `Personal ${params.page}`, space_kind: "normal" }],
      total: 201,
    };
  });
  render(setup({ scope: { ...scope, view: "admin" } }).draw());
  await screen.findByRole("button", { name: "Personal 1" });
  fireEvent.click(screen.getByRole("button", { name: "sidebar.department" }));
  const personal = screen.getByRole("button", { name: "sidebar.personal" });
  fireEvent.click(personal);
  intersect();
  expect(mocks.get).toHaveBeenCalledTimes(2);
  fireEvent.click(personal);
  intersect();
  const retry = await screen.findByRole("button", { name: "retry" });
  expect(screen.getByRole("button", { name: "Personal 1" })).toBeVisible();
  intersect();
  expect(attempts).toBe(1);
  fireEvent.click(retry);
  await screen.findByRole("button", { name: "Personal 2" });
  expect(mocks.get).toHaveBeenCalledTimes(4);
  expect(mocks.get).toHaveBeenLastCalledWith(
    "/api/v1/knowledge/space/admin/list",
    { params: { page: 2, page_size: 200, space_kind: "normal" } },
  );
});

it("collapses the management search on empty blur but keeps a query visible", () => {
  render(setup({ scope: { ...scope, view: "admin" } }).draw());
  fireEvent.click(screen.getByRole("button", { name: "sidebar.search" }));
  const input = screen.getByRole("searchbox");
  fireEvent.change(input, { target: { value: "Report" } });
  fireEvent.blur(input);
  expect(input).toBeVisible();
  fireEvent.change(input, { target: { value: "" } });
  fireEvent.blur(input);
  expect(screen.getByRole("button", { name: "sidebar.search" })).toBeVisible();
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(input).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "sidebar.search" }));
  expect(screen.getByRole("searchbox")).toBe(input);
  expect(input).toHaveFocus();
});

it.each(["ordinary", "admin"] as const)(
  "searches %s in its own scope and restores groups after clearing",
  async (view) => {
    const base = mocks.get.getMockImplementation()!;
    mocks.get.mockImplementation(
      async (url: string, options: { params: { keyword?: string } }) => {
        if (url.endsWith("/list")) {
          const rows = options.params.keyword
            ? [
                {
                  id: 10,
                  name: "Search result",
                  user_id: 99,
                  space_kind: "normal",
                },
              ]
            : [{ id: 7, name: "My space", space_kind: "normal" }];
          return view === "admin"
            ? { data: rows, total: rows.length }
            : { data: rows, has_more: false };
        }
        return base(url, options);
      },
    );
    const f = setup({ scope: { ...scope, view } });
    render(f.draw());
    await screen.findByRole("button", { name: "My space" });
    if (view === "admin") {
      expect(screen.queryByRole("searchbox")).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "sidebar.search" }));
    }
    const search = screen.getByRole("searchbox", { name: "sidebar.search" });
    if (view === "admin") expect(search).toHaveFocus();
    fireEvent.change(search, { target: { value: "Search" } });
    await screen.findByRole("button", { name: "Search result" });
    expect(screen.queryByRole("button", { name: "My space" })).toBeNull();
    expect(mocks.get).toHaveBeenCalledWith(
      `/api/v1/knowledge/space/${view === "admin" ? "admin/" : ""}list`,
      {
        params: {
          page_size: 200,
          keyword: "Search",
          ...(view === "admin" ? { page: 1, space_kind: "normal" } : { navigation: true }),
        },
      },
    );
    fireEvent.change(search, { target: { value: "" } });
    await screen.findByRole("button", { name: "My space" });
    expect(screen.queryByRole("button", { name: "Search result" })).toBeNull();
    expect(f.props.onSelect).not.toHaveBeenCalled();
  },
);

it("filters abnormal management spaces across search and paging, then restores all matching spaces", async () => {
  const intersect = observeSpaceEnd();
  mocks.copies.mockResolvedValue([
    {
      id: 88,
      name: "matching copy",
      user_id: 2,
      state: 0,
      job_id: "copy-job",
      job_state: "accepted",
      phase: "initializing",
      total_count: 10,
      succeeded_count: 0,
      failed_count: 0,
    },
  ]);
  mocks.get.mockImplementation(
    async (
      _url: string,
      options: {
        params: { page: number; keyword?: string; has_abnormal?: boolean; space_kind: string };
      },
    ) => {
      const query = options.params;
      if (!query.has_abnormal)
        return {
          data: [
            { id: 7, name: "Healthy department", space_kind: "department" },
            {
              id: 8,
              name: "Broken personal",
              space_kind: "normal",
              has_abnormal_files: true,
            },
          ],
          total: 2,
        };
      if (query.space_kind === "department" && query.page === 1)
        return { data: [{ id: 9, name: "Broken department", space_kind: "department" }], total: 201 };
      return query.page === 2
        ? {
            data: [
              {
                id: 10,
                name: "Later broken department",
                space_kind: "department",
                has_abnormal_files: true,
              },
            ],
            total: 201,
          }
        : {
            data: [
              {
                id: 8,
                name: "Broken personal",
                space_kind: "normal",
                has_abnormal_files: true,
              },
            ],
            total: 1,
          };
    },
  );
  const f = setup({ scope: { ...scope, view: "admin" } });
  render(f.draw());
  await screen.findByRole("button", { name: "Healthy department" });
  expect(
    await screen.findByRole("button", { name: /^matching copy/ }),
  ).toBeVisible();
  expect(
    screen
      .getAllByText("fileStatusAbnormal")
      .some((item) => item.closest("[data-tree-row]")),
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "sidebar.search" }));
  fireEvent.change(screen.getByRole("searchbox", { name: "sidebar.search" }), {
    target: { value: "matching" },
  });
  await waitFor(() =>
    expect(mocks.get).toHaveBeenCalledWith(
      "/api/v1/knowledge/space/admin/list",
      { params: { page: 1, page_size: 200, space_kind: "department", keyword: "matching" } },
    ),
  );
  fireEvent.click(
    screen.getByRole("combobox", { name: "fileStatusFilterLabel" }),
  );
  fireEvent.click(
    await screen.findByRole("option", { name: "fileStatusAbnormal" }),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "Healthy department" }),
    ).toBeNull(),
  );
  expect(screen.queryByRole("button", { name: /^matching copy/ })).toBeNull();
  expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/admin/list", {
    params: {
      page: 1,
      page_size: 200,
      keyword: "matching",
      space_kind: "department",
      has_abnormal: true,
    },
  });
  await screen.findByRole("button", { name: "Broken department" });
  intersect();
  await screen.findByRole("button", { name: /^Later broken department/ });
  expect(mocks.get).toHaveBeenLastCalledWith(
    "/api/v1/knowledge/space/admin/list",
    {
      params: {
        page: 2,
        page_size: 200,
        keyword: "matching",
        space_kind: "department",
        has_abnormal: true,
      },
    },
  );
  fireEvent.click(
    screen.getByRole("combobox", { name: "fileStatusFilterLabel" }),
  );
  fireEvent.click(
    await screen.findByRole("option", { name: "fileStatusFilterAll" }),
  );
  expect(
    await screen.findByRole("button", { name: "Healthy department" }),
  ).toBeVisible();
  expect(
    await screen.findByRole("button", { name: /^matching copy/ }),
  ).toBeVisible();
  expect(
    screen.queryByRole("button", { name: /^Later broken department/ }),
  ).toBeNull();
  expect(
    screen.queryByRole("button", { name: "sidebar.more_spaces" }),
  ).toBeNull();
  expect(screen.getByRole("searchbox", { name: "sidebar.search" })).toHaveValue(
    "matching",
  );
  expect(f.props.onSelect).not.toHaveBeenCalled();
});

it("resets the management abnormal filter on tenant change and retires its delayed result", async () => {
  let finish!: (value: object) => void;
  const pending = new Promise((resolve) => {
    finish = resolve;
  });
  mocks.get.mockImplementation(
    (_url: string, options: { params: { has_abnormal?: boolean } }) =>
      options.params.has_abnormal
        ? pending
        : Promise.resolve({
            data: [
              { id: 7, name: "Tenant A", tenant_id: 60, space_kind: "normal" },
            ],
            total: 1,
          }),
  );
  const f = setup({ scope: { ...scope, view: "admin" } });
  const view = render(f.draw());
  await screen.findByRole("button", { name: "Tenant A" });
  fireEvent.click(
    screen.getByRole("combobox", { name: "fileStatusFilterLabel" }),
  );
  fireEvent.click(
    await screen.findByRole("option", { name: "fileStatusAbnormal" }),
  );
  await waitFor(() =>
    expect(mocks.get).toHaveBeenCalledWith(
      "/api/v1/knowledge/space/admin/list",
      { params: { page: 1, page_size: 200, space_kind: "department", has_abnormal: true } },
    ),
  );
  mocks.get.mockResolvedValue({
    data: [
      { id: 9, name: "Tenant B", tenant_id: 202, space_kind: "department" },
    ],
    total: 1,
  });
  view.rerender(
    f.draw({
      ...f.props,
      scope: {
        ...scope,
        view: "admin",
        tenantId: 202,
        managementTenantId: 202,
      },
    }),
  );
  expect(await screen.findByRole("button", { name: "Tenant B" })).toBeVisible();
  expect(mocks.get).toHaveBeenCalledWith(
    "/api/v1/knowledge/space/admin/list",
    { params: { page: 1, page_size: 200, space_kind: "department" } },
  );
  await act(async () =>
    finish({
      data: [
        {
          id: 8,
          name: "Retired abnormal space",
          tenant_id: 60,
          space_kind: "normal",
          has_abnormal_files: true,
        },
      ],
      total: 1,
    }),
  );
  expect(
    screen.queryByRole("button", { name: /Retired abnormal space/ }),
  ).toBeNull();
  expect(screen.getByRole("button", { name: "Tenant B" })).toBeVisible();
});

it("ignores retired search results and advances sparse ordinary visible cursors", async () => {
  const intersect = observeSpaceEnd();
  let finish!: (value: object) => void;
  const slow = new Promise((resolve) => {
    finish = resolve;
  });
  const base = mocks.get.getMockImplementation()!;
  mocks.get.mockImplementation(
    (
      url: string,
      options: { params: { keyword?: string; cursor?: string } },
    ) => {
      if (!url.endsWith("/list")) return base(url, options);
      if (options.params.keyword === "Old") return slow;
      return Promise.resolve(
        options.params.cursor
          ? {
              data: [{ id: 12, name: "Later visible", user_id: 99 }],
              has_more: false,
            }
          : { data: [], has_more: true, next_cursor: "opaque/+==" },
      );
    },
  );
  const f = setup();
  render(f.draw());
  const search = screen.getByRole("searchbox", { name: "sidebar.search" });
  fireEvent.change(search, { target: { value: "Old" } });
  await waitFor(() =>
    expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/list", {
      params: { navigation: true, page_size: 200, keyword: "Old" },
    }),
  );
  fireEvent.change(search, { target: { value: "New" } });
  await waitFor(() => expect(mocks.get).toHaveBeenCalledWith("/api/v1/knowledge/space/list", {
    params: { navigation: true, page_size: 200, keyword: "New" },
  }));
  await waitFor(() => expect(screen.getAllByText("sidebar.empty")).toHaveLength(3));
  intersect();
  await screen.findByRole("button", { name: "Later visible" });
  await act(async () =>
    finish({ data: [{ id: 13, name: "Retired result" }], has_more: false }),
  );
  expect(screen.queryByText("Retired result")).toBeNull();
  expect(mocks.get).toHaveBeenLastCalledWith("/api/v1/knowledge/space/list", {
    params: { navigation: true, page_size: 200, keyword: "New", cursor: "opaque/+==" },
  });
});

it.each(["running", "failed"])(
  "keeps ready copy folders and actions available while task is %s",
  async (state) => {
    mocks.copies.mockResolvedValue([
      {
        id: 88,
        name: "Ready copy",
        user_id: 2,
        state: 1,
        job_id: "copy-job",
        job_state: state,
        phase: state === "failed" ? "failed" : "copying",
        total_count: 10,
        succeeded_count: 4,
        failed_count: state === "failed" ? 6 : 0,
      },
    ]);
    mocks.children.mockResolvedValue(
      page([
        { id: 9, knowledge_id: 88, file_name: "Copied folder", file_type: 0 },
      ]),
    );
    const f = setup();
    render(f.draw());
    const expand = await screen.findByRole("button", {
      name: "sidebar.expand Ready copy",
    });
    expect(
      screen.getByRole("button", { name: "more Ready copy" }),
    ).toBeVisible();
    fireEvent.click(expand);
    expect(
      await screen.findByRole("button", { name: "Copied folder" }),
    ).toBeVisible();
    expect(mocks.children).toHaveBeenCalledWith(88, {
      parent_id: null,
      file_type: 0,
      page_size: 100,
    });
  },
);

it("shows skeleton rows only under the open space and removes them on collapse", async () => {
  let finish!: () => void;
  mocks.children.mockImplementationOnce(() => new Promise(resolve => {
    finish = () => resolve(page([folder(9, "Late folder")]));
  }));
  const f = setup();
  render(f.draw());
  const expand = await screen.findByRole("button", { name: "sidebar.expand My space" });
  fireEvent.click(expand);
  const status = await screen.findByRole("status", { name: "sidebar.loading" });
  expect(status.closest("[data-tree-node]")).toBe(expand.closest("[data-tree-node]"));
  expect(status.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(6);
  fireEvent.click(screen.getByRole("button", { name: "sidebar.collapse My space" }));
  expect(status).not.toBeInTheDocument();
  await act(async () => finish());
  expect(screen.queryByRole("button", { name: "Late folder" })).toBeNull();
});

it("keeps the first space loading while a second space starts its own delay", async () => {
  mocks.get.mockImplementation((url: string) => Promise.resolve(
    url.endsWith("/mine") ? [{ id: 7, name: "First" }, { id: 8, name: "Second" }] : [],
  ));
  mocks.children.mockImplementation(() => new Promise(() => {}));
  const f = setup({ spaceId: 7 });
  render(f.draw());
  const first = await screen.findByRole("status", { name: "sidebar.loading" });
  fireEvent.click(screen.getByRole("button", { name: "sidebar.expand Second" }));
  expect(screen.getByRole("status", { name: "sidebar.loading" })).toBe(first);
  await waitFor(() => expect(screen.getAllByRole("status", { name: "sidebar.loading" })).toHaveLength(2));
});

it("keeps known leaves selectable without loading an active leaf space or its children", async () => {
  mocks.get.mockImplementation(async (url: string) => url.endsWith("/mine") ? [
    { id: 7, name: "Empty", has_child_folders: false },
    { id: 8, name: "Branch", has_child_folders: true },
  ] : []);
  const leaf = { ...folder(9, "Leaf"), knowledge_id: 8, has_child_folders: false };
  mocks.children.mockResolvedValue(page([leaf]));
  const f = setup({ spaceId: 7 });
  render(f.draw());
  fireEvent.click(await screen.findByRole("button", { name: "Empty" }));
  expect(f.props.onSelect).toHaveBeenCalledWith(7, null);
  expect(screen.queryByRole("button", { name: /sidebar\.(expand|collapse) Empty/ })).toBeNull();
  expect(mocks.children).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "sidebar.expand Branch" }));
  fireEvent.click(await screen.findByRole("button", { name: "Leaf" }));
  expect(f.props.onSelect).toHaveBeenCalledWith(8, 9);
  expect(screen.queryByRole("button", { name: "sidebar.expand Leaf" })).toBeNull();
  expect(mocks.children).toHaveBeenCalledTimes(1);
});

it("refreshes the affected section across page boundaries and keeps unrelated pages", async () => {
  const { client } = setup();
  const hits: string[] = [];
  const off: Array<() => void> = [];
  for (const [section, count] of [["department", 3], ["created", 1], ["joined", 1]] as const) {
    const observer = new InfiniteQueryObserver(client, {
      queryKey: [...knowledgeQueryKeys.scope(scope), "navigation-sections", section, "update_time"],
      queryFn: async ({ pageParam = 1 }) => {
        hits.push(section + pageParam);
        return { data: [{ id: section === "department" ? pageParam : section === "created" ? 7 : 8 }],
          next: pageParam < count ? pageParam + 1 : undefined };
      },
      getNextPageParam: (last) => last.next,
    });
    off.push(observer.subscribe(() => {}));
    await observer.refetch();
    for (let i = 1; i < count; i++) await observer.fetchNextPage();
  }
  expect(hits).toHaveLength(5);
  hits.length = 0;
  await refreshNavigation(client, scope, 7, { root: true });
  expect(hits.splice(0)).toEqual(["created1"]);
  await refreshNavigation(client, scope, 3, { pin: "department" });
  expect(hits.splice(0)).toEqual(["department1", "department2", "department3"]);
  await refreshNavigation(client, scope, 999, { pin: "joined" });
  expect(hits.splice(0)).toEqual(["joined1"]);
  await refreshNavigation(client, { ...scope, identityKey: "other" }, 7, { root: true });
  expect(hits).toEqual([]);
  off.forEach((unsubscribe) => unsubscribe());
});

it("limits stable-order root updates to the matching page and skips nested changes", async () => {
  const { client } = setup();
  const hits: number[] = [];
  const observer = new InfiniteQueryObserver(client, {
    queryKey: [...knowledgeQueryKeys.scope(scope), "navigation-sections", "created", "name"],
    queryFn: async ({ pageParam = 1 }) => {
      hits.push(pageParam);
      return { data: [{ id: pageParam, has_child_folders: pageParam === 2 && hits.length === 1 }], next: pageParam + 1 };
    },
    getNextPageParam: (last) => last.next,
  });
  const unsubscribe = observer.subscribe(() => {});
  await observer.refetch();
  await observer.fetchNextPage();
  await observer.fetchNextPage();
  hits.length = 0;
  await refreshNavigation(client, scope, 2, { root: false });
  expect(hits).toEqual([]);
  await refreshNavigation(client, scope, 2, { root: true });
  expect(hits).toEqual([2]);
  expect(observer.getCurrentResult().data?.pages[1].data[0].has_child_folders).toBe(true);
  unsubscribe();
});

it("refreshes legacy arrays, current search and abnormal catalogs without crossing views", async () => {
  const { client } = setup();
  const admin = { ...scope, view: "admin" as const };
  const legacy = [...knowledgeQueryKeys.scope(scope), "navigation-sections", "created", "name"];
  const search = [...knowledgeQueryKeys.scope(scope), "navigation-catalog", "abc", false, undefined, "update_time"];
  const abnormal = [...knowledgeQueryKeys.scope(admin), "navigation-catalog", "", true, "normal", "name"];
  const other = [...knowledgeQueryKeys.scope(admin), "navigation-catalog", "", true, "department", "name"];
  client.setQueryData(legacy, { pages: [{ data: [], legacy: [{ id: 7 }] }] });
  for (const key of [search, abnormal, other]) {
    client.setQueryData(key, { pages: [{ data: [{ id: key === other ? 8 : 7 }] }] });
  }
  const stale = (key: unknown[]) => client.getQueryState(key)?.isInvalidated;
  await refreshNavigation(client, scope, 7, { root: true });
  expect([legacy, search, abnormal, other].map(stale)).toEqual([true, true, false, false]);
  await refreshNavigation(client, admin, 7, { root: false });
  expect([abnormal, other].map(stale)).toEqual([true, false]);
});

it("windows long space lists without removing the selection or a focused block", async () => {
  const blocks = new Map<Element, (visible: boolean) => void>();
  vi.stubGlobal("IntersectionObserver", class {
    constructor(private callback: IntersectionObserverCallback) {}
    observe(target: Element) {
      if (target.tagName === "LI") blocks.set(target, (isIntersecting) => this.callback(
        [{ isIntersecting, target } as IntersectionObserverEntry], this as unknown as IntersectionObserver,
      ));
    }
    disconnect() {}
    unobserve() {}
  });
  const data = Array.from({ length: 600 }, (_, i) => ({ id: i + 1, name: `Root ${i + 1}`, has_child_folders: false }));
  mocks.get.mockImplementation(async (url) =>
    url.endsWith("/mine") ? { data, total: data.length } : { data: [], total: 0 });
  const { container } = render(setup({ spaceId: 300 }).draw());
  await screen.findByTitle("Root 300");
  expect(container.querySelectorAll("[data-tree-row]").length).toBeLessThan(100);
  expect(screen.queryByTitle("Root 600")).toBeNull();
  const reveal = [...blocks.values()].pop()!;
  act(() => reveal(true));
  const last = screen.getByTitle("Root 600");
  fireEvent.focus(last);
  act(() => reveal(false));
  expect(screen.getByTitle("Root 600")).toBe(last);
  fireEvent.blur(last);
  expect(screen.queryByTitle("Root 600")).toBeNull();
  expect(screen.getByTitle("Root 300")).toBeTruthy();
});
