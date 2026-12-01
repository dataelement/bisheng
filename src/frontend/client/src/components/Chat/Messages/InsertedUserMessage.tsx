import { CopyButton } from "~/components/Chat/MessageCopyButton";
import { cn } from "~/utils";

interface InsertedUserMessageProps {
    text: string;
    className?: string;
}

/**
 * A message the user sent into a running answer, shown on the answer's timeline
 * where the run read it. It has the bubble and copy action of a user row
 * (`dsh-user-message`), so the timeline reads as a new turn: what the run
 * writes next renders below it.
 */
export function InsertedUserMessage({ text, className }: InsertedUserMessageProps) {
    return (
        <div className={cn("dsh-user-message flex w-full justify-end py-2", className)} data-testid="inserted-user-message">
            <div className="flex min-w-0 max-w-[80%] flex-col items-end">
                <div className="dsh-user-bubble w-fit max-w-full whitespace-pre-wrap rounded-[10px] bg-blue-500/[0.07] px-3 py-2 text-sm text-text-1 [overflow-wrap:anywhere]">
                    {text}
                </div>
                <div className="dsh-message-actions mt-1.5 flex items-center justify-end gap-1">
                    <CopyButton text={text} />
                </div>
            </div>
        </div>
    );
}
