import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import type { AgentEvent } from "~/api/chatApi";
import type { MemoryItem } from "~/api/memory";
import DeepThinkingGroup from "~/components/Chat/Messages/DeepThinkingGroup";

// F132 (AC-87, 2026-11-14): the items a turn looked up are listed on its search step,
// and searches fired back to back read as one step.
const mockList = jest.fn();
jest.mock("~/api/memory", () => ({
  ...jest.requireActual("~/api/memory"),
  listMemoryItemsApi: () => mockList(),
}));
// Reasoning text itself is not under test here (it reads a Recoil setting).
jest.mock("~/components/Chat/Messages/ThinkingContent", () => ({
  __esModule: true,
  default: ({ reasoning }: { reasoning: string }) => <p>{reasoning}</p>,
}));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string, options?: Record<string, unknown>) =>
    options && Object.keys(options).length ? `${key}|${Object.values(options).join("|")}` : key,
}));

const item = (id: string, content: string): MemoryItem => ({
  id,
  content,
  type: "fact",
  status: "active",
  recorded_at: "2026-11-14 08:00",
  event_time: null,
  source: { scene: "daily", app_id: null, app_name: null, chat_id: "c1", origin: "explicit" },
  pinned: false,
  has_detail: false,
});

const search = (id: string, ids: string[]): AgentEvent =>
  ({
    type: "tool_call",
    tool_call_id: id,
    tool_name: "memory_search",
    args: { redacted: true, op: "search", item_ids: [] },
    results: { redacted: true, op: "search", item_ids: ids, ok: true, reason_code: null },
  }) as unknown as AgentEvent;

const write = (id: string, op: string, ids: string[]): AgentEvent =>
  ({
    type: "tool_call",
    tool_call_id: id,
    tool_name: "memory_write",
    args: { redacted: true, op, item_ids: [] },
    results: { redacted: true, op, item_ids: ids, ok: true, reason_code: null },
  }) as unknown as AgentEvent;

function MemorySettingsDestination() {
  const { pathname, state } = useLocation();
  return <h1>{pathname} for {state?.memoryItemId} from {state?.settingsOrigin?.path}</h1>;
}

function renderGroup(events: AgentEvent[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/c/c1?view=chat#last"]}>
        <Routes>
          <Route path="/c/c1" element={<DeepThinkingGroup events={events} isStreaming={true} />} />
          <Route path="/settings/memory" element={<MemorySettingsDestination />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockList.mockResolvedValue([item("a", "Trip to Hainan in December"), item("b", "Prefers short answers")]);
});

it("merges back-to-back searches into one row and lists their distinct items on demand", async () => {
  renderGroup([search("s1", ["a", "b"]), search("s2", ["b", "a"])]);
  const rows = screen.getAllByRole("button", { name: /memory\.step\.done_search/ });
  expect(rows).toHaveLength(1);
  expect(rows[0]).toHaveTextContent("memory.step.done_search|2");
  expect(mockList).not.toHaveBeenCalled();

  fireEvent.click(rows[0]);
  const firstHit = await screen.findByRole("link", { name: "Trip to Hainan in December" });
  expect(firstHit).toHaveAttribute("href", "/settings/memory");
  expect(screen.getByRole("link", { name: "Prefers short answers" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "memory.delete" })).not.toBeInTheDocument();

  fireEvent.click(firstHit);
  expect(screen.getByRole("heading")).toHaveTextContent("/settings/memory for a from /c/c1?view=chat#last");
});

it("keeps searches separated by reasoning as separate rows", () => {
  renderGroup([
    search("s1", ["a"]),
    { type: "thinking", content: "Look again." } as unknown as AgentEvent,
    search("s2", ["b"]),
  ]);
  expect(screen.getAllByRole("button", { name: /memory\.step\.done_search\|1/ })).toHaveLength(2);
});

it("says the items are gone when none of them is in the viewer's own memory", async () => {
  renderGroup([search("s1", ["x"])]);
  fireEvent.click(screen.getByRole("button", { name: /memory\.step\.done_search/ }));
  expect(await screen.findByText("memory.step.hits_gone")).toBeInTheDocument();
});

it("does not open an empty search", () => {
  renderGroup([search("s1", [])]);
  expect(screen.queryByRole("button", { name: /memory\.step/ })).toBeNull();
  expect(screen.getByText("memory.step.done_search_empty")).toBeInTheDocument();
});

it("opens a correction to show the new item, not the replaced one", async () => {
  renderGroup([write("w1", "correct", ["a", "old"])]);
  fireEvent.click(screen.getByRole("button", { name: /memory\.step\.done_correct/ }));
  expect(await screen.findByRole("link", { name: "Trip to Hainan in December" })).toBeInTheDocument();
  expect(screen.getAllByRole("link")).toHaveLength(1);
});

it("does not open a forget", () => {
  renderGroup([write("w1", "forget", ["a"])]);
  expect(screen.queryByRole("button", { name: /memory\.step/ })).toBeNull();
  expect(screen.getByText("memory.step.done_forget")).toBeInTheDocument();
});
