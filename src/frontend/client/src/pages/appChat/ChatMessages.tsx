// @ts-strict-ignore
import { ConversationMessages, type ConversationMessageSlots } from "@bisheng/chat";
import {
  messagesForPresentation,
  asRecord,
  displayText,
  describeRun,
  createRunLabels,
  type ChatMessage,
} from "@bisheng/chat/core";
import { ClientChatMarkdown } from "./components/ClientChatMarkdown";
import { MessageCheckbox } from "~/components/Chat/MessageSelection";
import { ChatErrorCard } from "~/components/ChatErrorCard";
import { ClientMessageFooter } from "./components/ClientMessageFooter";
import { ClientMessageAttachments } from "./components/ClientMessageAttachments";
import { ClientUserActions } from "./components/ClientUserActions";
import { emitAreaTextEvent, EVENT_TYPE } from "./useAreaText";
import { useMemo } from "react";
import { useRecoilValue } from "recoil";
import type { CitationReferencesDesktopPayload } from "~/components/Chat/Messages/Content/CitationReferencesDrawer";
import { SelectionMessagesProvider, SelectAllBelowBanner } from "~/components/Chat/MessageSelection";
import type { SelectableMessage } from "~/hooks/useMessageSelection";
import { useLocalize } from "~/hooks";
import InputForm from "./components/InputForm";
import { GuideQuestions } from "./components/GuideQuestions";
import { bishengConfState, currentChatState, currentRunningState } from "./store/atoms";
import { memoryStepLabel } from "~/components/Memory/memoryStep";
import { MemorySearchHits } from "~/components/Memory/MemorySearchHits";
import { dataCallOf, useStableDataCalls } from "@bisheng/chat/data-answer";
import { buildTurnItems, ConversationRows, DATA_SOURCE_STEP_I18N } from "@bisheng/chat/steps";
import { ClientChatHost } from "~/components/Chat/ClientChatHost";
import { DataAnswer, parseQueryResult, QueryDetail } from "~/components/Chat/DataAnswer";
import { isMemoryRun, maskMemoryRuns, memoryRunItemIds } from "./appMemory";
import { useMessage } from "./useMessages";

// F028: only question + answer category rows are selectable. Intermediate
// rows (tool, flow, knowledge, node_run, system, ...) stay out of the
// selection model so the pair-group walk (question → adjacent answers)
// finds the right neighbors. Order preserved so adjacency works.
const _SELECTABLE_CATEGORIES = new Set(["question", "answer", "agent_answer", "output_msg", "stream_msg"]);

const dataStepOf = (message: ChatMessage) =>
  message.raw.interrupted ? undefined : DATA_SOURCE_STEP_I18N[String(asRecord(message.payload).tool_key)];

type ChatMessagesProps = {
  readOnly: any;
  title: string;
  logo: React.ReactNode;
  disabledSearch?: boolean;
  isGuestMode?: boolean;
  onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
  activeCitationMessageId?: string | null;
  /** F028: selection mode is active for this chat — show the "select all below" bar. */
  selectionActive?: boolean;
};
export default function ChatMessages({
  readOnly,
  title,
  logo,
  disabledSearch = false,
  isGuestMode = false,
  onOpenCitationPanel,
  activeCitationMessageId = null,
  selectionActive = false,
}: ChatMessagesProps) {
  const { messageScrollRef, messages, chatId } = useMessage(readOnly);
  const { inputForm, guideWord, inputDisabled, error, running } = useRecoilValue(currentRunningState);
  const chatState = useRecoilValue(currentChatState);
  const config = useRecoilValue(bishengConfState);
  const localize = useLocalize();

  // F028 selection messages — filtered to question + answer categories so
  // ``buildPairGroup`` (array-position adjacency) walks the right
  // neighbors. Keep the relative order from the source list.
  const selectableMessages = useMemo<SelectableMessage[]>(() => {
    return (messages ?? [])
      .filter((m: any) => m?.id != null && _SELECTABLE_CATEGORIES.has(m?.category))
      .map((m: any) => ({
        messageId: String(m.id),
        parentMessageId: "",
        isCreatedByUser: m.category === "question",
      }));
  }, [messages]);

  const flow = chatState?.flow;
  const isWorkflow = Number(flow?.flow_type) === 10;
  const remark = flow?.guide_word;
  const runLabels = createRunLabels(localize);
  const rows = messagesForPresentation(
    remark ? [{ category: "guide_word", message: remark, chat_ui_key: `${chatId}:greeting` }, ...messages] : messages,
    { mode: isWorkflow ? "workflow" : "assistant", sessionKey: chatId ?? "" },
  );
  // The step group words memory runs itself; workflow rows get their label here.
  const presented = isWorkflow ? maskMemoryRuns(rows, (step) => memoryStepLabel(step, localize)) : rows;
  const answerCalls = useStableDataCalls(presented);
  const items = buildTurnItems(presented, {
    catalog: flow,
    labels: runLabels,
    running: Boolean(running) && !isWorkflow,
    groupRuns: !isWorkflow,
  });
  const lastItem = items[items.length - 1];

  const slots: ConversationMessageSlots = {
    runPresentation: (message) =>
      isMemoryRun(message)
        ? { title: message.text || localize("memory.tool_operation"), unavailable: false }
        : dataStepOf(message)
          ? { title: localize(dataStepOf(message)![message.final ? "done" : "running"]), unavailable: false }
          : describeRun(message, flow, runLabels),
    // F132: a memory search run opens to the items it returned (owner's own list).
    runDetail: (message) => {
      const call = dataCallOf(message);
      const result = call && parseQueryResult(call);
      if (result) return <QueryDetail query={result} />;
      if (!isMemoryRun(message)) return undefined;
      const ids = memoryRunItemIds(message);
      return ids.length ? <MemorySearchHits itemIds={ids} /> : undefined;
    },
    content: (text, message) =>
      message.category === "credit_exhausted" ? (
        <ChatErrorCard errorType="credit_exhausted" errorCode={26121} />
      ) : ["divider", "separator"].includes(message.category) ? (
        localize(text)
      ) : (
        <DataAnswer content={text} calls={answerCalls(message.key)} streaming={!message.final}>
          {(extras) => (
            <ClientChatMarkdown
              content={text}
              citations={message.raw.citations as import("@bisheng/chat").ChatCitation[] | undefined}
              messageId={message.sourceMessageId}
              onOpenCitationPanel={onOpenCitationPanel}
              {...extras}
            />
          )}
        </DataAnswer>
      ),
    attachments: (message) => (
      <ClientMessageAttachments message={message} conversationId={chatId ?? ""} isGuestMode={isGuestMode} />
    ),
    selection: (message) =>
      selectionActive && message.sourceMessageId && ["user", "answer"].includes(message.kind) ? (
        <MessageCheckbox
          chatId={chatId ?? ""}
          messageId={message.sourceMessageId}
          className="mt-2 ml-2 shrink-0"
        />
      ) : undefined,
    footer: (message, contentRef) =>
      message.category === "credit_exhausted" ? undefined : message.kind === "user" ? (
        !readOnly && (
          <ClientUserActions
            createTime={displayText(message.raw.create_time)}
            text={message.text}
            canResend={!error?.code && !inputDisabled && !isWorkflow}
            searchUrl={!disabledSearch ? config?.dialog_quick_search : undefined}
          />
        )
      ) : (
        <ClientMessageFooter
          message={message}
          contentRef={contentRef}
          readOnly={Boolean(readOnly)}
          hideFeedback={isGuestMode}
          onOpenCitationPanel={onOpenCitationPanel}
          activeCitationMessageId={activeCitationMessageId}
        />
      ),
  };

  const handleChoice = (message: ChatMessage, value: string) => {
    const payload = asRecord(message.payload);
    emitAreaTextEvent({
      action: EVENT_TYPE.MESSAGE_INPUT,
      data: {
        nodeId: payload.node_id,
        msgId: message.raw.id,
        message: JSON.stringify({ ...payload, hisValue: value }),
        data: { [String(payload.key)]: value },
      },
    });
  };

  return (
    <div
      id="messageScrollPanne"
      data-live-history=""
      data-testid="app-chat-messages"
      ref={messageScrollRef}
      className="dsh-chat-message-scroll h-full overflow-y-auto scrollbar-on-scroll"
    >
      <SelectionMessagesProvider messages={selectableMessages}>
        {selectionActive && messages.length > 0 && <SelectAllBelowBanner scrollRef={messageScrollRef} />}
        <div className="dsh-chat-content">
          <ClientChatHost><ConversationRows
            items={items}
            slots={slots}
            waiting={Boolean(running) && !isWorkflow && lastItem?.type === "message" && lastItem.message.kind === "user"}
            renderOther={(message) => (
              <ConversationMessages
                messages={[message]}
                canExecute={!readOnly}
                labels={{
                  confirm: localize("com_bschoose_confirm"),
                  confirmed: localize("com_bschoose_confirmed"),
                  thinking: localize("com_bs_reasoning_thinking"),
                  completed: localize("com_bs_reasoning_done"),
                  stopped: localize("appChat.stopped"),
                }}
                onChoice={handleChoice}
                slots={{ ...slots, title: () => title, avatar: () => logo }}
              />
            )}
          /></ClientChatHost>
          {isWorkflow && guideWord && !error?.code && !inputDisabled && !inputForm && !readOnly && (
            <GuideQuestions questions={guideWord} />
          )}
          {isWorkflow && !readOnly && !error?.code && inputForm && (
            <InputForm data={inputForm} flow={flow} logo={logo} />
          )}
        </div>
      </SelectionMessagesProvider>
    </div>
  );
}
