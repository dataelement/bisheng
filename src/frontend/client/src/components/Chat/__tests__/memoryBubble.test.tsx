import { render, screen } from "@testing-library/react";
import type { AgentToolCall, ChatMessage } from "~/api/chatApi";
import AiMessageBubble from "../AiMessageBubble";
import { ToolCallDisplay as SharedToolCall } from "@bisheng/chat/steps";
import { ClientChatHost } from "../ClientChatHost";

jest.mock("~/hooks/useShowThinking", () => ({ useShowThinking: () => true }));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
  useAuthContext: () => ({ user: { id: 1, username: "alice" } }),
}));
jest.mock("~/hooks/queries/data-provider", () => ({ useGetBsConfig: () => ({ data: undefined }) }));
jest.mock("~/hooks/useMessageSelection", () => ({ useMessageSelection: () => ({ isActiveForChat: () => false }) }));
jest.mock("~/components/Chat/MessageSelection", () => ({
  ExportSelectionButton: () => null,
  MessageCheckbox: () => null,
}));
// The task-turn panel pulls the linsight stream stack, which is not under test here.
jest.mock("~/components/Linsight/Execution/TaskTurnPanel", () => ({ TaskTurnPanel: () => null }));
jest.mock("~/pages/appChat/components/ClientChatMarkdown", () => ({
    ClientChatMarkdown: ({ content }: { content: string }) => <div>{content}</div>,
}));
jest.mock("~/components/Chat/Messages/Content/CitationReferencesDrawer", () => ({
  __esModule: true,
  default: ({ actionButtons }: { actionButtons?: React.ReactNode }) => <div>{actionButtons}</div>,
}));
jest.mock("~/components/Voice/TextToSpeechButton", () => ({ TextToSpeechButton: () => null }));
jest.mock("~/components/Chat/MessageFeedbackButtons", () => ({ MessageFeedbackButtons: () => null }));
jest.mock("~/components/Chat/MessageCopyButton", () => ({ CopyButton: () => null }));
jest.mock("~/components/Chat/attachments/ChatHistoryFileRow", () => ({ ChatHistoryFileRow: () => null }));
jest.mock("~/components/Chat/attachments/MediaAttachmentChip", () => ({
  MediaAttachmentChip: () => null,
  isMediaChipFile: () => false,
}));
jest.mock("~/components/Chat/Messages/Content/MessageImage", () => ({ MessageImage: () => null }));

const ToolCallDisplay = (props: { toolCall: AgentToolCall }) => <ClientChatHost><SharedToolCall {...props} /></ClientChatHost>;

const answer = (overrides: Partial<ChatMessage>): ChatMessage => ({
  messageId: "101",
  parentMessageId: "100",
  conversationId: "c1",
  sender: "assistant",
  text: "Noted.",
  category: "agent_answer",
  events: [{ type: "text", content: "Noted." }],
  ...overrides,
});

it("keeps the reply timestamp without a separate memory footer", () => {
  const createdAt = "2026-12-01T01:59:00.000Z";
  const { container } = render(<AiMessageBubble message={answer({
    createdAt,
    memory: { turn_id: "t-9", has_write: true, has_attribution: true },
  })} />);
  expect(container.querySelector(".dsh-response-actions")?.lastElementChild).toHaveAttribute("datetime", createdAt);
  expect(container.querySelector('[data-slot^="memory-notice"]')).toBeNull();
});

it("renders a redacted memory tool event as a placeholder without its raw structure (AC-87)", () => {
  const { container } = render(
    <ToolCallDisplay
      toolCall={{
        tool_call_id: "tc1",
        tool_name: "memory_search",
        args: { redacted: true, op: "search", item_ids: ["m-secret-1"] },
        results: { redacted: true, op: "search", item_ids: ["m-secret-1", "m-secret-2"] },
      }}
    />,
  );
  // Names what the call did (a search that found 2), never the ids or payload.
  expect(screen.getByText("memory.step.done_search")).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/redacted|m-secret|item_ids/);
  expect(screen.queryByRole("link")).toBeNull();
});

it("treats any redacted payload as a memory operation, even under another name (AC-87)", () => {
  const { container } = render(
    <ToolCallDisplay
      toolCall={{
        tool_call_id: "tc2",
        tool_name: "unknown_tool",
        // Older rows persisted args as a JSON string.
        args: JSON.stringify({ redacted: true, op: "remember", item_ids: ["m-secret-3"] }) as unknown as Record<string, unknown>,
        results: null,
      }}
    />,
  );
  // A finished write with no output is read as not remembered.
  expect(screen.getByText("memory.step.failed_remember")).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/m-secret|unknown_tool/);
});

it("keeps ordinary tool calls unchanged (AC-87)", () => {
  const { container } = render(
    <ToolCallDisplay
      toolCall={{ tool_call_id: "tc3", tool_name: "calculator", display_name: "Calculator", args: { a: 1 }, results: "2" }}
    />,
  );
  expect(container.textContent).not.toMatch(/memory\.step\./);
  expect(screen.getByText("shared:run_steps.state_tool_done")).toBeInTheDocument();
});
