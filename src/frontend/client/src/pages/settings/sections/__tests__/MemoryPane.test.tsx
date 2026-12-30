import { ApiError } from "@bisheng/api-client";
import { Notifier, notification } from "@bisheng/ui";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { MemoryItem } from "~/api/memory";
import * as elementSize from "~/hooks/useElementSize";
import { ConfirmProvider } from "~/Providers/ConfirmContext";
import { MemoryPane } from "../MemoryPane";

const mockApi = {
  listMemoryItemsApi: jest.fn(),
  getMemorySettingApi: jest.fn(),
  updateMemorySettingApi: jest.fn(),
  addMemoryItemApi: jest.fn(),
  editMemoryItemApi: jest.fn(),
  deleteMemoryItemApi: jest.fn(),
  clearMemoryItemsApi: jest.fn(),
  getMemoryItemDetailApi: jest.fn(),
  reviseMemoryItemApi: jest.fn(),
};

const mockAnnouncePolite = jest.fn();
jest.mock("~/Providers/AnnouncerContext", () => ({
  useLiveAnnouncer: () => ({ announcePolite: mockAnnouncePolite }),
}));

jest.mock("~/api/memory", () => ({
  ...jest.requireActual("~/api/memory"),
  listMemoryItemsApi: (...args: unknown[]) => mockApi.listMemoryItemsApi(...args),
  getMemorySettingApi: (...args: unknown[]) => mockApi.getMemorySettingApi(...args),
  updateMemorySettingApi: (...args: unknown[]) => mockApi.updateMemorySettingApi(...args),
  addMemoryItemApi: (...args: unknown[]) => mockApi.addMemoryItemApi(...args),
  editMemoryItemApi: (...args: unknown[]) => mockApi.editMemoryItemApi(...args),
  deleteMemoryItemApi: (...args: unknown[]) => mockApi.deleteMemoryItemApi(...args),
  clearMemoryItemsApi: (...args: unknown[]) => mockApi.clearMemoryItemsApi(...args),
  getMemoryItemDetailApi: (...args: unknown[]) => mockApi.getMemoryItemDetailApi(...args),
  reviseMemoryItemApi: (...args: unknown[]) => mockApi.reviseMemoryItemApi(...args),
}));
// The markdown renderer pulls ESM-only plugins; the detail text itself is what is under test.
jest.mock("~/components/Chat/Messages/Content/MarkdownLite", () => ({
  __esModule: true,
  default: ({ content }: { content: string }) => <div data-testid="markdown">{content}</div>,
}));

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string, options?: Record<string, unknown>) =>
    options && Object.keys(options).length ? `${key}|${Object.values(options).join("|")}` : key,
}));

const item = (overrides: Partial<MemoryItem>): MemoryItem => ({
  id: "m1",
  content: "Prefers short answers",
  type: "preference",
  status: "active",
  recorded_at: "2026-11-01 09:30",
  event_time: null,
  source: { scene: "daily", app_id: null, app_name: null, chat_id: "c1", origin: "explicit" },
  pinned: true,
  has_detail: false,
  ...overrides,
});

const ITEMS: MemoryItem[] = [
  item({}),
  item({
    id: "m2",
    content: "Team offsite in Hangzhou",
    type: "fact",
    recorded_at: "2026-11-02 10:00",
    event_time: "2026-12-05",
    source: { scene: "assistant", app_id: "a1", app_name: "Travel helper", chat_id: "c2", origin: "auto" },
    pinned: false,
  }),
  item({
    id: "m3",
    content: "Uses metric units",
    type: "fact",
    recorded_at: null,
    source: { scene: "manual", app_id: null, app_name: null, chat_id: null, origin: "manual" },
    pinned: false,
  }),
];

function renderPane(highlightItemId?: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ConfirmProvider>
        <MemoryPane highlightItemId={highlightItemId} />
        <Notifier />
      </ConfirmProvider>
    </QueryClientProvider>,
  );
}

const rowOf = (text: string) => screen.getByRole("button", { name: text }).closest("tr") as HTMLElement;

beforeEach(() => {
  mockAnnouncePolite.mockClear();
  mockApi.listMemoryItemsApi.mockReset().mockResolvedValue(ITEMS);
  mockApi.getMemorySettingApi.mockResolvedValue({ enabled: true, timezone: "Asia/Taipei" });
  mockApi.updateMemorySettingApi.mockImplementation(async (enabled: boolean) => ({ enabled, timezone: null }));
  mockApi.addMemoryItemApi.mockResolvedValue({ item_id: "m9" });
  mockApi.editMemoryItemApi.mockResolvedValue({ item_id: "m8", replaced_item_id: "m1" });
  mockApi.deleteMemoryItemApi.mockResolvedValue(undefined);
  mockApi.clearMemoryItemsApi.mockResolvedValue(undefined);
});

afterEach(() => {
  act(() => notification.closeAll());
});

it("shows loading while fetching the memory list and while retrying after a failure", async () => {
  let rejectInitial!: (error: Error) => void;
  let resolveRetry: (items: MemoryItem[]) => void = () => { throw new Error("Retry has not started"); };
  mockApi.listMemoryItemsApi
    .mockImplementationOnce(() => new Promise<MemoryItem[]>((_, reject) => { rejectInitial = reject; }))
    .mockImplementationOnce(() => new Promise<MemoryItem[]>((resolve) => { resolveRetry = resolve; }));

  renderPane();

  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  expect(await screen.findByRole("status")).toHaveTextContent("com_list_loading");
  expect(screen.queryByText("memory.empty")).not.toBeInTheDocument();
  rejectInitial(new Error("Memory list unavailable"));
  const retry = await screen.findByRole("button", { name: "memory.retry" });
  expect(screen.getByText("memory.load_failed")).toBeInTheDocument();

  fireEvent.click(retry);

  expect(await screen.findByRole("status")).toHaveTextContent("com_list_loading");
  expect(retry).not.toBeInTheDocument();
  resolveRetry(ITEMS);
  expect(await screen.findByText("Prefers short answers")).toBeInTheDocument();
  expect(screen.queryByText("com_list_loading")).not.toBeInTheDocument();
});

it("scrolls to the target once it renders and clears its highlight after three seconds", async () => {
  jest.useFakeTimers();
  const frames: FrameRequestCallback[] = [];
  const requestFrame = jest.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => frames.push(callback));
  const scroll = jest.spyOn(Element.prototype, "scrollIntoView").mockImplementation(() => {});
  try {
    renderPane("m2");
    await screen.findByRole("button", { name: "Team offsite in Hangzhou" });
    const target = rowOf("Team offsite in Hangzhou");
    const highlightClass = "motion-safe:[&>td]:animate-search-result-highlight";
    expect(target).toHaveClass(highlightClass, "motion-reduce:[&>td]:!bg-blue-50");
    expect(rowOf("Prefers short answers")).not.toHaveClass(highlightClass);

    act(() => frames.splice(0).forEach((callback) => callback(0)));
    expect(scroll.mock.contexts).toEqual([target]);
    expect(mockApi.getMemoryItemDetailApi).not.toHaveBeenCalled();
    act(() => jest.advanceTimersByTime(2999));
    expect(target).toHaveClass(highlightClass);
    act(() => jest.advanceTimersByTime(1));
    expect(target).not.toHaveClass(highlightClass);
  } finally {
    requestFrame.mockRestore();
    scroll.mockRestore();
    jest.useRealTimers();
  }
});

it("shows memories in a table, ordered by category with their last update (AC-88)", async () => {
  mockApi.listMemoryItemsApi.mockResolvedValue([ITEMS[1], ITEMS[0], ITEMS[2]]);
  renderPane();
  const table = within(await screen.findByRole("table", { name: /^memory\.list_title/ }));
  expect(table.getAllByRole("columnheader").map((header) => header.textContent)).toEqual([
    "memory.field.content",
    "memory.field.type",
    "memory.updated_at",
  ]);
  expect(table.getAllByRole("button").map((button) => button.textContent)).toEqual([
    "Prefers short answers",
    "Team offsite in Hangzhou",
    "Uses metric units",
  ]);
  expect(within(rowOf("Prefers short answers")).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
    "Prefers short answers",
    "memory.type.preference",
    "2026-11-01",
  ]);
  expect(within(rowOf("Team offsite in Hangzhou")).queryByText(/2026-12-05|Travel helper/)).toBeNull();
  expect(within(rowOf("Uses metric units")).getByText("—")).toBeInTheDocument();
});

it("filters rows by category and lets the user reset the filter when no rows match", async () => {
  jest.spyOn(elementSize, "useElementSize").mockReturnValue({ width: 720, height: 360 });
  renderPane();
  const tableElement = await screen.findByRole("table", { name: /^memory\.list_title/ });
  const table = within(tableElement);
  const filter = table.getByRole("combobox", { name: "memory.filter_type · memory.filter_all" });

  fireEvent.click(filter);
  fireEvent.click(await screen.findByRole("option", { name: "memory.type.fact" }));
  expect(filter).toHaveAccessibleName("memory.filter_type · memory.type.fact");
  expect(table.getByRole("button", { name: "Team offsite in Hangzhou" })).toBeInTheDocument();
  expect(table.getByRole("button", { name: "Uses metric units" })).toBeInTheDocument();
  expect(table.queryByRole("button", { name: "Prefers short answers" })).not.toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /^memory\.list_title/ })).toHaveTextContent("3");

  fireEvent.click(filter);
  fireEvent.click(await screen.findByRole("option", { name: "memory.type.experience" }));
  const emptyState = screen.getByRole("status");
  expect(emptyState).toHaveTextContent("memory.filter_empty");
  expect(emptyState.querySelector('[aria-hidden="true"] svg')).toBeInTheDocument();
  expect(tableElement).toHaveAccessibleDescription("memory.filter_empty");
  expect(table.queryByRole("button", { name: "Uses metric units" })).not.toBeInTheDocument();

  fireEvent.click(filter);
  fireEvent.click(await screen.findByRole("option", { name: "memory.filter_all" }));
  expect(filter).toHaveAccessibleName("memory.filter_type · memory.filter_all");
  expect(table.getAllByRole("button")).toHaveLength(3);
  expect(screen.queryByText("memory.filter_empty")).not.toBeInTheDocument();
});

it("filters rows by content as the user types, ignoring case, together with the category filter", async () => {
  jest.spyOn(elementSize, "useElementSize").mockReturnValue({ width: 720, height: 360 });
  renderPane();
  const tableElement = await screen.findByRole("table", { name: /^memory\.list_title/ });
  const table = within(tableElement);
  const search = screen.getByRole("searchbox", { name: "memory.search_placeholder" });

  fireEvent.change(search, { target: { value: "  HANGZHOU " } });
  expect(table.getAllByRole("button").map((button) => button.textContent)).toEqual(["Team offsite in Hangzhou"]);
  expect(screen.getByRole("heading", { name: /^memory\.list_title/ })).toHaveTextContent("3");

  fireEvent.change(search, { target: { value: "s" } });
  const filter = table.getByRole("combobox", { name: "memory.filter_type · memory.filter_all" });
  fireEvent.click(filter);
  fireEvent.click(await screen.findByRole("option", { name: "memory.type.preference" }));
  expect(table.getAllByRole("button").map((button) => button.textContent)).toEqual(["Prefers short answers"]);

  fireEvent.change(search, { target: { value: "tokyo" } });
  expect(screen.getByRole("status")).toHaveTextContent("memory.filter_empty");
  expect(tableElement).toHaveAccessibleDescription("memory.filter_empty");

  fireEvent.click(filter);
  fireEvent.click(await screen.findByRole("option", { name: "memory.filter_all" }));
  fireEvent.change(search, { target: { value: "" } });
  expect(table.getAllByRole("button").map((button) => button.textContent)).toEqual(
    expect.arrayContaining(["Prefers short answers", "Team offsite in Hangzhou", "Uses metric units"]),
  );
  expect(screen.queryByText("memory.filter_empty")).not.toBeInTheDocument();
});

const LONG = item({ id: "d1", content: "Weekly report format", type: "experience", has_detail: true });
const PLAIN = item({ id: "d2", content: "Likes iced coffee", has_detail: false });

async function openMemory(content: string) {
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(content) }));
  const dialog = within(await screen.findByRole("dialog", { name: "memory.detail_label" }));
  return dialog.getByRole("textbox", { name: "memory.revise_label" });
}

it("shows memory details in a dialog over the list and restores focus on close (AC-88)", async () => {
  mockApi.listMemoryItemsApi.mockResolvedValue([LONG, PLAIN]);
  mockApi.getMemoryItemDetailApi.mockResolvedValue("- Conclusion first\n- Then the process");
  renderPane();
  const table = await screen.findByRole("table", { name: /^memory\.list_title/ });
  const trigger = within(table).getByRole("button", { name: "Weekly report format" });
  // The list shows summaries only; nothing is read until a memory is opened.
  expect(mockApi.getMemoryItemDetailApi).not.toHaveBeenCalled();
  expect(screen.queryByText(/full_text/)).toBeNull();

  fireEvent.click(trigger);
  const details = await screen.findByRole("dialog", { name: "memory.detail_label" });
  const dialog = within(details);
  expect(dialog.getByRole("heading", { name: "Weekly report format" })).toBeInTheDocument();
  expect(dialog.getByText("memory.field.type").nextSibling).toHaveTextContent("memory.type.experience");
  expect(dialog.getByText("memory.field.source").nextSibling).toHaveTextContent("memory.source.daily");
  expect(dialog.getByText("memory.updated_at").nextSibling).toHaveTextContent("2026-11-01 09:30");
  expect(dialog.queryByRole("button", { name: "memory.edit" })).toBeNull();
  expect(dialog.getByRole("button", { name: "memory.delete" })).toBeInTheDocument();
  expect(await dialog.findByTestId("markdown")).toHaveTextContent("- Conclusion first - Then the process");
  expect(mockApi.getMemoryItemDetailApi).toHaveBeenCalledWith("d1");
  expect(table).toBeInTheDocument();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();

  fireEvent.click(dialog.getByRole("button", { name: "memory.close" }));
  await waitFor(() => expect(details).not.toBeInTheDocument());
  await waitFor(() => expect(trigger).toHaveFocus());

  await openMemory("Likes iced coffee");
  expect(screen.queryByTestId("markdown")).toBeNull();
  expect(screen.getByText("memory.no_detail")).toBeInTheDocument();
});

it("asks before discarding an unsent AI instruction with Escape", async () => {
  mockApi.listMemoryItemsApi.mockResolvedValue([PLAIN]);
  renderPane();
  const box = await openMemory("Likes iced coffee");
  fireEvent.change(box, { target: { value: "Make it hot coffee" } });

  fireEvent.keyDown(box, { key: "Escape" });
  const confirmation = await screen.findByRole("dialog", { name: "com_subscription.unsaved_edits_confirm_close" });
  fireEvent.click(within(confirmation).getByRole("button", { name: "memory.cancel" }));
  expect(box).toHaveValue("Make it hot coffee");
  await waitFor(() => expect(box).toHaveFocus());

  fireEvent.keyDown(box, { key: "Escape" });
  const retry = within(await screen.findByRole("dialog", { name: "com_subscription.unsaved_edits_confirm_close" }));
  fireEvent.click(retry.getByRole("button", { name: "memory.close" }));
  await waitFor(() => expect(box).not.toBeInTheDocument());
  expect(await openMemory("Likes iced coffee")).toHaveValue("");
});

it("lets the AI change a memory, follows the new version, and undoes it (AC-107)", async () => {
  const revised = item({ id: "d9", content: "Weekly report: conclusion only", type: "experience", has_detail: true });
  mockApi.listMemoryItemsApi.mockResolvedValue([LONG]);
  mockApi.getMemoryItemDetailApi.mockImplementation(async (id: string) => (id === "d9" ? "Conclusion only" : "Old detail"));
  mockApi.reviseMemoryItemApi.mockResolvedValue({
    item_id: "d9",
    changed: true,
    previous: { summary: "Weekly report format", detail: "Old detail", type: "experience", event_time: null },
  });
  mockApi.editMemoryItemApi.mockResolvedValue({ item_id: "d10", replaced_item_id: "d9" });
  renderPane();
  await openMemory("Weekly report format");

  const dialog = within(screen.getByRole("dialog", { name: "memory.detail_label" }));
  const box = dialog.getByRole("textbox", { name: "memory.revise_label" });
  fireEvent.change(box, { target: { value: "Keep only the conclusion" } });
  mockApi.listMemoryItemsApi.mockResolvedValue([revised]);
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(mockApi.reviseMemoryItemApi).toHaveBeenCalledWith("d1", "Keep only the conclusion"));
  expect(await dialog.findByText("Weekly report: conclusion only")).toBeInTheDocument();
  expect(await dialog.findByText("Conclusion only")).toBeInTheDocument();
  expect(screen.getByText("memory.revised")).toBeInTheDocument();
  expect(box).toHaveValue("");

  // Undo edits the new version back to the previous one, details included.
  mockApi.listMemoryItemsApi.mockResolvedValue([{ ...LONG, id: "d10" }]);
  fireEvent.click(screen.getByRole("button", { name: "memory.undo" }));
  await waitFor(() =>
    expect(mockApi.editMemoryItemApi).toHaveBeenCalledWith("d9", {
      content: "Weekly report format",
      type: "experience",
      event_time: null,
      detail: "Old detail",
    }),
  );
  expect(await dialog.findByText("Weekly report format")).toBeInTheDocument();
  expect(screen.queryByText("memory.revised")).toBeNull();
});

it("shows that the AI is working while a change is in flight (AC-107)", async () => {
  mockApi.listMemoryItemsApi.mockResolvedValue([PLAIN]);
  mockApi.reviseMemoryItemApi.mockReturnValue(new Promise(() => {}));
  renderPane();
  const box = await openMemory("Likes iced coffee");
  fireEvent.change(box, { target: { value: "Make it hot coffee" } });
  fireEvent.keyDown(box, { key: "Enter" });

  expect(await screen.findByText("memory.revising")).toBeInTheDocument();
  expect(box).toBeDisabled();
  expect(screen.getByRole("button", { name: "memory.close" })).toBeDisabled();
  fireEvent.keyDown(box, { key: "Escape" });
  expect(screen.getByRole("dialog", { name: "memory.detail_label" })).toBeInTheDocument();
  // One busy button: the spinner takes the arrow's place instead of sitting next to it.
  const send = screen.getByRole("button", { name: "memory.revise_send" });
  expect(send).toHaveAttribute("aria-busy", "true");
  expect(send.querySelectorAll("svg")).toHaveLength(1);
});

it("keeps the request and reports an AI revision failure in the notification (AC-107)", async () => {
  mockApi.listMemoryItemsApi.mockResolvedValue([LONG]);
  mockApi.getMemoryItemDetailApi.mockResolvedValue("Old detail");
  mockApi.reviseMemoryItemApi.mockRejectedValueOnce(new ApiError({ status_code: 500 }, {
    message: "The AI could not revise this memory",
  }));
  renderPane();
  await openMemory("Weekly report format");
  const box = screen.getByRole("textbox", { name: "memory.revise_label" });
  fireEvent.change(box, { target: { value: "Make it nicer" } });
  fireEvent.click(screen.getByRole("button", { name: "memory.revise_send" }));
  const error = await screen.findByText("The AI could not revise this memory");
  const notifier = error.closest<HTMLElement>("[data-bisheng-notice]")!;
  const dialog = screen.getByRole("dialog", { name: "memory.detail_label" });
  expect(notifier).toContainElement(error);
  expect(dialog).not.toContainElement(error);
  expect(mockAnnouncePolite).toHaveBeenCalledWith({ message: error.textContent, isStatus: true });
  expect(box).toHaveValue("Make it nicer");

  const closeNotice = within(notifier).getByLabelText("Close");
  fireEvent.pointerDown(closeNotice);
  fireEvent.click(closeNotice);
  expect(screen.getByRole("dialog", { name: "memory.detail_label" })).toBe(dialog);
  expect(screen.queryByRole("dialog", { name: "com_subscription.unsaved_edits_confirm_close" })).toBeNull();

  mockApi.reviseMemoryItemApi.mockResolvedValueOnce({
    item_id: "d1",
    changed: false,
    previous: { summary: "Weekly report format", detail: "Old detail", type: "experience", event_time: null },
  });
  fireEvent.click(screen.getByRole("button", { name: "memory.revise_send" }));
  expect(await screen.findByText("memory.revise_unchanged")).toBeInTheDocument();
});

it("shows a manually added item as added by hand (AC-88)", async () => {
  renderPane();
  await openMemory("Uses metric units");
  expect(screen.getByText("memory.field.source").nextSibling).toHaveTextContent("memory.source.manual");
});

it("asks for confirmation and keeps it open while clearing everything (AC-89)", async () => {
  let finishClear!: () => void;
  mockApi.clearMemoryItemsApi.mockReturnValueOnce(new Promise<void>((resolve) => {
    finishClear = resolve;
  }));
  renderPane();
  await screen.findByText("Prefers short answers");

  fireEvent.click(screen.getByRole("button", { name: "memory.clear" }));
  const dialog = await screen.findByRole("alertdialog", { name: "memory.clear_confirm_title" });
  expect(mockApi.clearMemoryItemsApi).not.toHaveBeenCalled();

  mockApi.listMemoryItemsApi.mockResolvedValue([]);
  const clear = within(dialog).getByRole("button", { name: "memory.clear_confirm_ok" });
  fireEvent.click(clear);
  await waitFor(() => expect(mockApi.clearMemoryItemsApi).toHaveBeenCalledTimes(1));
  expect(clear).toBeDisabled();
  expect(clear).toHaveAttribute("aria-busy", "true");
  expect(within(dialog).getByRole("button", { name: "com_knowledge.defer" })).toBeDisabled();
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(dialog).toBeInTheDocument();

  await act(async () => finishClear());
  expect(await screen.findByText("memory.empty")).toBeInTheDocument();
});

it("cancelling the confirmation keeps every item (AC-89)", async () => {
  renderPane();
  await screen.findByText("Prefers short answers");
  const clearTrigger = screen.getByRole("button", { name: "memory.clear" });
  fireEvent.click(clearTrigger);
  fireEvent.click(await screen.findByRole("button", { name: "com_knowledge.defer" }));
  await waitFor(() => expect(clearTrigger).toHaveFocus());
  expect(mockApi.clearMemoryItemsApi).not.toHaveBeenCalled();
  expect(screen.getByText("Prefers short answers")).toBeInTheDocument();
});

it("shows a clear failure on the memory list (AC-89)", async () => {
  mockApi.clearMemoryItemsApi.mockRejectedValueOnce(new Error("Could not clear the memories"));
  renderPane();
  await screen.findByText("Prefers short answers");

  fireEvent.click(screen.getByRole("button", { name: "memory.clear" }));
  fireEvent.click(await screen.findByRole("button", { name: "memory.clear_confirm_ok" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Could not clear the memories");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(screen.getByText("Prefers short answers")).toBeInTheDocument();
});

it("adds an item with one box and deletes one from its detail dialog (AC-89)", async () => {
  renderPane();
  await screen.findByText("Prefers short answers");
  expect(within(rowOf("Prefers short answers")).queryByRole("button", { name: "memory.edit" })).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "memory.add" }));
  fireEvent.change(await screen.findByRole("textbox", { name: "memory.add_title" }), { target: { value: "Likes green tea" } });
  fireEvent.click(screen.getByRole("button", { name: "memory.save" }));
  await waitFor(() =>
    expect(mockApi.addMemoryItemApi).toHaveBeenCalledWith({ content: "Likes green tea", type: "fact", event_time: null }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

  const draft = await openMemory("Team offsite in Hangzhou");
  fireEvent.change(draft, { target: { value: "Update the venue" } });
  const deleteButton = screen.getByRole("button", { name: "memory.delete" });
  fireEvent.click(deleteButton);
  const confirmation = await screen.findByRole("alertdialog", { name: "memory.delete_confirm_title" });
  expect(mockApi.deleteMemoryItemApi).not.toHaveBeenCalled();
  fireEvent.click(within(confirmation).getByRole("button", { name: "com_knowledge.defer" }));
  await waitFor(() => expect(deleteButton).toHaveFocus());
  expect(draft).toHaveValue("Update the venue");
  expect(mockApi.deleteMemoryItemApi).not.toHaveBeenCalled();

  let finishRefresh!: (items: MemoryItem[]) => void;
  mockApi.listMemoryItemsApi.mockReturnValueOnce(new Promise<MemoryItem[]>((resolve) => {
    finishRefresh = resolve;
  }));
  fireEvent.click(deleteButton);
  fireEvent.click(await screen.findByRole("button", { name: "com_knowledge.confirm_delete_action" }));
  await waitFor(() => expect(mockApi.deleteMemoryItemApi).toHaveBeenCalledWith("m2"));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.queryByRole("button", { name: "Team offsite in Hangzhou" })).not.toBeInTheDocument();
  await act(async () => finishRefresh(ITEMS.filter((memory) => memory.id !== "m2")));
});

it("shows the backend reason when an add is rejected, and keeps the dialog open (AC-89)", async () => {
  mockApi.addMemoryItemApi.mockRejectedValueOnce(new Error("Looks like a password; not saved"));
  renderPane();
  await screen.findByText("Prefers short answers");

  fireEvent.click(screen.getByRole("button", { name: "memory.add" }));
  fireEvent.change(await screen.findByRole("textbox", { name: "memory.add_title" }), { target: { value: "password: hunter2" } });
  fireEvent.click(screen.getByRole("button", { name: "memory.save" }));
  expect(await screen.findByText("Looks like a password; not saved")).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "memory.add_title" })).toHaveValue("password: hunter2");
});

it("shows the switch on by default and saves a change (AC-68)", async () => {
  renderPane();
  const toggle = await screen.findByRole("switch", { name: "memory.switch_label" });
  await waitFor(() => expect(toggle).toBeChecked());
  fireEvent.click(toggle);
  await waitFor(() => expect(mockApi.updateMemorySettingApi).toHaveBeenCalledWith(false));
  await waitFor(() => expect(toggle).not.toBeChecked());
});

it("keeps the list and every action available with my memory off (AC-90)", async () => {
  mockApi.getMemorySettingApi.mockResolvedValue({ enabled: false, timezone: null });
  renderPane();
  await screen.findByText("Prefers short answers");
  const toggle = screen.getByRole("switch", { name: "memory.switch_label" });
  await waitFor(() => expect(toggle).not.toBeChecked());

  expect(screen.getByRole("button", { name: "memory.add" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "memory.clear" })).toBeEnabled();
  await openMemory("Prefers short answers");
  fireEvent.click(screen.getByRole("button", { name: "memory.delete" }));
  fireEvent.click(await screen.findByRole("button", { name: "com_knowledge.confirm_delete_action" }));
  await waitFor(() => expect(mockApi.deleteMemoryItemApi).toHaveBeenCalledWith("m1"));
});
