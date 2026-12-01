import type { ChatMessage } from "~/api/chatApi";
import { CopyButton } from "./MessageCopyButton";
import { MessageQueuedNote } from "./RunMessageNotes";

interface PendingSteerMessagesProps {
    messages: ChatMessage[];
}

/**
 * Messages sent into the run in progress that it has not read yet. They wait
 * here, above the input box, instead of at the end of the message list: the
 * run is still writing above them there. When the run reads one, it appears on
 * the answer's timeline and the run's next work renders below it.
 */
export function PendingSteerMessages({ messages }: PendingSteerMessagesProps) {
    if (!messages.length) return null;
    return (
        <div className="flex flex-col items-end gap-2 pb-3" data-testid="pending-steer-messages">
            {messages.map((message) => (
                <div key={String(message.messageId)} className="flex max-w-[80%] flex-col items-end">
                    <div className="dsh-user-bubble line-clamp-2 w-fit max-w-full whitespace-pre-wrap rounded-[10px] bg-blue-500/[0.07] px-3 py-2 text-sm text-text-2 [overflow-wrap:anywhere]">
                        {message.text}
                    </div>
                    <div className="dsh-message-actions flex items-center justify-end gap-1">
                        <MessageQueuedNote readAtNextStep />
                        <CopyButton text={message.text} />
                    </div>
                </div>
            ))}
        </div>
    );
}
