import type { AgentEvent } from "~/api/chatApi";
import { ASK_USER_TOOL_NAME } from "~/store/runAskUser";
import { USER_MESSAGE_STEP_TYPE } from "../steerRows";

type ToolCallEvent = Extract<AgentEvent, { type: "tool_call" }>;

/** A vertical block in the rendered transcript. */
export type DisplayBlock =
    | { kind: "group"; events: AgentEvent[] }
    | { kind: "text"; content: string }
    /** A question the run asked the user, with the user's answer. */
    | { kind: "question"; event: ToolCallEvent }
    /** A message the user sent into the run, where the run read it. */
    | { kind: "user_message"; text: string };

/**
 * Text of a `user_message` call. It is in `args.text`: a stored row parses
 * `results`, so they may no longer be the string that was sent.
 */
function userMessageText(ev: ToolCallEvent): string {
    const text = (ev.args as { text?: unknown } | undefined)?.text;
    if (typeof text === "string") return text;
    return typeof ev.results === "string" ? ev.results : "";
}

/**
 * Split an ordered AgentEvent[] into display blocks. Consecutive thinking +
 * tool_call events become one "group" block (the deep-thinking wrapper);
 * each text event becomes its own "text" block.
 */
export function groupEventsForDisplay(events: AgentEvent[]): DisplayBlock[] {
    const blocks: DisplayBlock[] = [];
    let current: AgentEvent[] | null = null;

    const flushGroup = () => {
        if (current && current.length > 0) {
            blocks.push({ kind: "group", events: current });
        }
        current = null;
    };

    for (const ev of events) {
        if (ev.type === "text") {
            flushGroup();
            blocks.push({ kind: "text", content: ev.content });
            continue;
        }
        if (ev.type === "tool_call" && ev.tool_type === USER_MESSAGE_STEP_TYPE) {
            flushGroup();
            blocks.push({ kind: "user_message", text: userMessageText(ev) });
            continue;
        }
        if (ev.type === "tool_call" && ev.tool_name === ASK_USER_TOOL_NAME) {
            // The open question is the card above the input box, not a tool
            // step; once answered it shows as its own question-and-answer block.
            if (ev.results == null || ev.inflight) continue;
            flushGroup();
            blocks.push({ kind: "question", event: ev });
            continue;
        }
        if (current == null) current = [];
        current.push(ev);
    }
    flushGroup();
    return blocks;
}
