import {
  asRecord,
  describeRun,
  displayText,
  isMemoryRun,
  parsePayload,
  sourceId,
  splitMessageContent,
  type ChatMessage,
  type RunLabels,
} from "@bisheng/chat/core";
import type { AgentEvent } from "~/api/chatApi";
import { STOPPED_TOOL_NOTE } from "~/hooks/unifiedRun";
import { DATA_SOURCE_STEP_I18N } from "~/utils/toolCallName";

type ToolCallEvent = Extract<AgentEvent, { type: "tool_call" }>;

/** What the conversation renders: a message, or the thinking and tool calls between two answers. */
export type TurnItem =
  | { type: "message"; key: string; message: ChatMessage }
  | { type: "process"; key: string; events: AgentEvent[]; live: boolean; withFiles: ChatMessage[] };

export interface TurnOptions {
  /** The application detail, which lists the tools, knowledge bases and workflows the viewer may see. */
  catalog: unknown;
  labels: RunLabels;
  /** The round is still running, so its last group stays open. */
  running: boolean;
  /** Workflows keep their node progress and run rows as separate messages. */
  groupRuns: boolean;
}

const TOOL_INPUT = /^Tool input:\s*([\s\S]*?)(?:\n\nTool output:|$)/;
const TOOL_ERROR = /^Error:\s*/;
/** Tags that let a knowledge result name its source (see normaliseKnowledgeResults). */
const KNOWLEDGE_SOURCE = /<(?:knowledge_base_name|file_title|retrieval_error)>/;

/** Notices the runtime attached to an answer, e.g. a file it could not read. */
export function runtimeWarningsOf(message: ChatMessage): string[] {
  const notices = asRecord(message.payload).runtime_warnings ?? asRecord(parsePayload(message.raw.extra)).runtime_warnings;
  return Array.isArray(notices) ? notices.filter((item): item is string => typeof item === "string") : [];
}

/** The live end frame carries the output only; the input is then in the accumulated log. */
function runInput(message: ChatMessage, payload: Record<string, unknown>): string {
  const stored = displayText(payload.input_str);
  if (stored) return stored;
  return TOOL_INPUT.exec(displayText(message.raw.thought ?? message.raw.intermediate_steps))?.[1].trim() ?? "";
}

function memoryCall(message: ChatMessage, payload: Record<string, unknown>): ToolCallEvent {
  const output = displayText(payload.output);
  return {
    type: "tool_call",
    tool_call_id: message.key,
    tool_name: sourceId(payload.tool_key) ?? "memory_write",
    args: asRecord(payload.redacted === true ? payload : parsePayload(payload.input_str)),
    results: parsePayload(output.replace(TOOL_ERROR, "")),
    error: TOOL_ERROR.test(output) ? output : null,
    inflight: !message.final,
  };
}

export function runToToolCall(message: ChatMessage, { catalog, labels }: Pick<TurnOptions, "catalog" | "labels">): ToolCallEvent {
  const payload = asRecord(message.payload);
  if (isMemoryRun(message)) return memoryCall(message, payload);

  const toolKey = sourceId(payload.tool_key) ?? "";
  const { interrupted, ...raw } = message.raw;
  const run = describeRun({ ...message, raw }, catalog, labels);
  const phase = [labels.used, labels.using, labels.searched, labels.searching]
    .find((label) => run.title.startsWith(`${label} `));
  const name = phase ? run.title.slice(phase.length + 1) : "";
  // "Deleted", "offline" and "no access" are complete sentences; only a real name fits the step wording.
  const named = !run.unavailable && name !== "" && name !== labels.knowledgeHidden;
  const output = displayText(payload.output);
  const failed = TOOL_ERROR.test(output);
  const input = runInput(message, payload);
  const args = parsePayload(input);
  const results = failed ? null : parsePayload(output);
  const isKnowledge = message.category === "knowledge"
    && (!output || (Array.isArray(results) && !results.length) || KNOWLEDGE_SOURCE.test(output));

  return {
    type: "tool_call",
    tool_call_id: message.key,
    tool_name: toolKey,
    display_name: named ? name : run.title,
    title: named && (message.category !== "knowledge" || isKnowledge) || DATA_SOURCE_STEP_I18N[toolKey] ? undefined : run.title,
    tool_type: isKnowledge ? "knowledge" : "tool",
    // Some tools log their input as plain text, which is shown as it is.
    args: (input ? args : undefined) as ToolCallEvent["args"],
    results,
    error: interrupted ? STOPPED_TOOL_NOTE : failed ? output.replace(TOOL_ERROR, "") : null,
    inflight: !message.final && !interrupted,
  };
}

/** Fold each unbroken run of thinking and tool calls into one group; everything else stays a message. */
export function buildTurnItems(messages: readonly ChatMessage[], options: TurnOptions): TurnItem[] {
  const items: TurnItem[] = [];
  const openGroup = (key: string) => {
    const last = items[items.length - 1];
    if (last?.type === "process") return last;
    const group: Extract<TurnItem, { type: "process" }> = { type: "process", key: `${key}:process`, events: [], live: false, withFiles: [] };
    items.push(group);
    return group;
  };

  for (const message of messages) {
    if (message.kind === "hidden") continue;
    if (message.kind === "reasoning") {
      const group = openGroup(message.key);
      group.events.push({ type: "thinking", content: message.text || message.reasoning });
      if (message.files.length) group.withFiles.push(message);
      continue;
    }
    if (message.kind === "run" && options.groupRuns) {
      const group = openGroup(message.key);
      group.events.push(runToToolCall(message, options));
      if (message.files.length) group.withFiles.push(message);
      continue;
    }
    if (message.kind === "answer") {
      const { text, reasoning } = splitMessageContent(message.text);
      const thinking = message.reasoning || reasoning;
      if (thinking) openGroup(message.key).events.push({ type: "thinking", content: thinking });
      const stopped = message.raw.stopped === true || message.raw.remark === "break_answer";
      const empty = !text && !message.files.length && !stopped && !runtimeWarningsOf(message).length;
      // An answer that has only thinking so far is already shown by its group.
      if (empty && (message.final || items[items.length - 1]?.type === "process")) continue;
      items.push({ type: "message", key: message.key, message });
      continue;
    }
    items.push({ type: "message", key: message.key, message });
  }

  const last = items[items.length - 1];
  if (options.running && last?.type === "process") last.live = true;
  return items;
}
