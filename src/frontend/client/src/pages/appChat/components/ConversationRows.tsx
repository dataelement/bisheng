import { Fragment, useRef, type ReactNode } from "react";
import type { ConversationMessageSlots } from "@bisheng/chat";
import { asRecord, displayText, splitMessageContent, type ChatMessage } from "@bisheng/chat/core";
import DeepThinkingGroup from "~/components/Chat/Messages/DeepThinkingGroup";
import { RunStoppedNote } from "~/components/Chat/RunMessageNotes";
import { runtimeWarningsOf, type TurnItem } from "../assistantTurns";

type RowSlots = Pick<ConversationMessageSlots, "content" | "attachments" | "selection" | "footer">;

interface ConversationRowsProps {
  items: readonly TurnItem[];
  slots: RowSlots;
  /** The round is running and nothing of it is on screen yet. */
  waiting?: boolean;
  /** Forms, choices, node progress and other rows this layout does not draw. */
  renderOther: (message: ChatMessage) => ReactNode;
}

const PendingDot = () => <span aria-hidden className="inline-block size-3 animate-pulse-scale rounded-full bg-text-1" />;

function UserRow({ message, slots }: { message: ChatMessage; slots: RowSlots }) {
  const contentRef = useRef<HTMLDivElement>(null);
  return (
    <div className="dsh-user-message flex items-start justify-end gap-2">
      {slots.selection && <div className="mr-auto">{slots.selection(message)}</div>}
      <div className="flex min-w-0 flex-col items-end">
        {slots.attachments?.(message)}
        {message.text && (
          <div
            ref={contentRef}
            className="dsh-user-bubble w-fit max-w-full whitespace-pre-wrap [overflow-wrap:anywhere]"
          >
            {message.text}
          </div>
        )}
        {slots.footer?.(message, contentRef)}
      </div>
    </div>
  );
}

function AnswerRow({ message, slots }: { message: ChatMessage; slots: RowSlots }) {
  const contentRef = useRef<HTMLDivElement>(null);
  const { text } = splitMessageContent(message.text);
  const stopped = message.raw.stopped === true || message.raw.remark === "break_answer";
  const sender = displayText(message.raw.sender);
  const receiver = displayText(asRecord(message.raw.receiver).user_name);
  // A credit notice is a card, and carries no text of its own.
  const hasBody = Boolean(text) || message.category === "credit_exhausted";
  return (
    <div className="dsh-assistant-message flex items-start gap-2">
      {slots.selection?.(message)}
      <div className="min-w-0 flex-1">
        {sender && <p className="mb-1 text-caption text-text-3">{sender}</p>}
        <div ref={contentRef}>
          {hasBody && <div className="bs-mkdown message-content break-words">{slots.content(text, message)}</div>}
          {slots.attachments?.(message)}
        </div>
        {receiver && <p className="text-body-sm text-primary">@ {receiver}</p>}
        {!hasBody && !message.final && !stopped && !message.files.length && <PendingDot />}
        {stopped && <RunStoppedNote />}
        {runtimeWarningsOf(message).map((warning) => (
          <p key={warning} role="status" className="mt-2 text-body-sm text-warning">{warning}</p>
        ))}
        {message.final && (hasBody || message.files.length > 0) && slots.footer?.(message, contentRef)}
      </div>
    </div>
  );
}

const ROW_KINDS = new Set(["answer", "file", "system", "unknown"]);

/** App conversations in the daily-chat layout: bubbles for questions, full-width answers, one line per run of steps. */
export function ConversationRows({ items, slots, waiting = false, renderOther }: ConversationRowsProps) {
  return (
    <>
      {items.map((item) => {
        if (item.type === "process") {
          return (
            <div key={item.key} className="dsh-assistant-message" data-testid="app-chat-process">
              <DeepThinkingGroup events={item.events} isStreaming={item.live} />
              {item.withFiles.map((message) => <Fragment key={message.key}>{slots.attachments?.(message)}</Fragment>)}
            </div>
          );
        }
        const { message } = item;
        if (message.kind === "user") return <UserRow key={item.key} message={message} slots={slots} />;
        if (["divider", "separator"].includes(message.category) || !ROW_KINDS.has(message.kind)) {
          return <Fragment key={item.key}>{renderOther(message)}</Fragment>;
        }
        return <AnswerRow key={item.key} message={message} slots={slots} />;
      })}
      {waiting && <div className="dsh-assistant-message" data-testid="app-chat-waiting"><PendingDot /></div>}
    </>
  );
}
