import { act, renderHook } from "@testing-library/react";
import {
  exportChatSnapshot, recordChatHistory, recordChatSample,
  setChatDiagnosticsEnabled, useChatDiagnosticsEnabled,
} from "./chatDiagnostics";

afterEach(() => {
  act(() => setChatDiagnosticsEnabled(false));
  jest.restoreAllMocks();
});

it("does not record by default and clears the buffer when disabled", () => {
  const { result } = renderHook(useChatDiagnosticsEnabled);
  expect(result.current).toBe(false);
  recordChatHistory("disabled", "start");
  act(() => setChatDiagnosticsEnabled(true));
  recordChatHistory("enabled", "result", 0);
  expect(JSON.parse(exportChatSnapshot()).entries).toEqual([
    expect.objectContaining({ conversationId: "enabled", rows: 0 }),
  ]);
  act(() => setChatDiagnosticsEnabled(false));
  expect(JSON.parse(exportChatSnapshot()).entries).toEqual([]);
});

it("keeps recent geometry and counts without copying chat text", () => {
  const now = jest.spyOn(Date, "now").mockReturnValue(1000);
  renderHook(useChatDiagnosticsEnabled);
  act(() => setChatDiagnosticsEnabled(true));
  recordChatHistory("old", "start");
  now.mockReturnValue(31001);
  const root = document.createElement("div");
  root.innerHTML = '<div class="dsh-chat-message-scroll"><div class="dsh-user-message">private question</div></div>';
  recordChatSample("save", {
    routeId: "new", conversationId: "current", messages: 2, listed: 2,
    liveRows: 1, loading: false, streaming: true, historyError: false,
  }, root);
  const json = exportChatSnapshot();
  expect(json).not.toContain("private question");
  expect(JSON.parse(json).entries).toEqual([
    expect.objectContaining({ layout: expect.objectContaining({ users: 1, assistants: 0 }) }),
  ]);
});
