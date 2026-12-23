import { useRef } from "react";
import { asRecord, type ChatMessage } from "@bisheng/chat/core";
import { toDataCall, type DataCall } from "~/components/Chat/DataAnswer/queryResult";

/** A finished `query_data` run row, or null. Its payload is `{ tool_key, input_str, output }`. */
export function dataCallOf(message: ChatMessage): DataCall | null {
  const payload = asRecord(message.payload);
  if (message.kind !== "run" || payload.tool_key !== "query_data" || !message.final || !payload.output) return null;
  return toDataCall(payload.input_str, payload.output);
}

/** The queries behind each answer: those of its own turn that finished before it. Keyed by message. */
export function dataCallsByAnswer(messages: ChatMessage[]): Map<string, DataCall[]> {
  const byAnswer = new Map<string, DataCall[]>();
  let calls: DataCall[] = [];
  for (const message of messages) {
    if (message.kind === "user") calls = [];
    const call = dataCallOf(message);
    if (call) calls = [...calls, call];
    else if (message.kind === "answer" && calls.length) byAnswer.set(message.key, calls);
  }
  return byAnswer;
}

const NO_CALLS: DataCall[] = [];

/** Rows are normalized on every render; an answer keeps its array until a query is added. */
export function useStableDataCalls(messages: ChatMessage[]): (key: string) => DataCall[] {
  const kept = useRef(new Map<string, DataCall[]>());
  const next = dataCallsByAnswer(messages);
  for (const [key, calls] of next) {
    const before = kept.current.get(key);
    if (before?.length === calls.length && before.every((call, i) => call.output === calls[i].output)) next.set(key, before);
  }
  kept.current = next;
  return (key) => next.get(key) ?? NO_CALLS;
}
