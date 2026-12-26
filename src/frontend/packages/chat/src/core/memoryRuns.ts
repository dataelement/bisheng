import { describeMemoryStep, mergeMemorySearchSteps, type MemoryStep } from "./memoryStep";

type Row = Record<string, unknown>;

/** The built-in memory tools; a third-party tool that merely starts with "memory_" is not one. */
const MEMORY_TOOL_NAMES = new Set(["memory_write", "memory_search"]);

/**
 * Memory tool runs in assistant chat (AC-09 owner view): the persisted run is
 * already redacted to `{redacted, op, item_ids, ok, reason_code}`. Render a label for
 * what the run did instead of the raw JSON, and keep the default "tool was deleted" title away
 * (memory tools are built in, so they are never in the assistant's tool list).
 */
const RUN_PAYLOAD_FIELDS = ["input_str", "input", "output", "args", "results", "result", "tool_input", "tool_output"];

function parseMaybeJson(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function asObject(value: unknown): Row {
  const parsed = parseMaybeJson(value);
  return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Row) : {};
}

export function isMemoryRunPayload(payload: unknown): boolean {
  const record = asObject(payload);
  const name = [record.tool_key, record.tool_name, record.name].find((item) => typeof item === "string");
  if (typeof name === "string" && MEMORY_TOOL_NAMES.has(name)) return true;
  if (record.redacted === true) return true;
  return RUN_PAYLOAD_FIELDS.some((field) => asObject(record[field]).redacted === true);
}

interface RunLike {
  kind?: string;
  category?: string;
  payload?: unknown;
  text?: string;
  reasoning?: string;
  raw?: Row;
}

export function isMemoryRun(message: RunLike): boolean {
  return message.kind === "run" && message.category !== "node_run" && isMemoryRunPayload(message.payload);
}

const RUN_INPUT_FIELDS = ["input_str", "input", "args", "tool_input"];
const RUN_OUTPUT_FIELDS = ["output", "results", "result", "tool_output"];

function firstRedacted(record: Row, fields: string[]): Row | undefined {
  for (const field of fields) {
    const value = asObject(record[field]);
    if (value.redacted === true) return value;
  }
  return undefined;
}

/** What a memory run did, read from its redacted input and output (see describeMemoryStep). */
export function memoryRunStep(message: RunLike & { status?: unknown }): MemoryStep {
  const record = asObject(message.payload);
  const name = [record.tool_key, record.tool_name, record.name].find((item) => typeof item === "string");
  const output = firstRedacted(record, RUN_OUTPUT_FIELDS);
  // A failed call is stored as "Error: <redacted json>" (api/v1/callback.py on_tool_error).
  const errored = RUN_OUTPUT_FIELDS.some((field) => typeof record[field] === "string" && /^Error:/.test(record[field] as string));
  return describeMemoryStep({
    tool_name: typeof name === "string" ? name : null,
    args: firstRedacted(record, RUN_INPUT_FIELDS) ?? (record.redacted === true ? record : undefined),
    results: output,
    error: errored || undefined,
    // The start frame carries only the input; the end frame adds the output.
    inflight: !output && !errored && record.redacted !== true,
  });
}

/** Item ids a masked memory search run returned (ids only), for the run's detail list. */
export function memoryRunItemIds(message: { raw?: Row }): string[] {
  const ids = message.raw?.memory_item_ids;
  return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === "string") : [];
}

/**
 * Replace every field a run card could display with a content-free label for that run.
 * Memory searches fired back to back (often in parallel) become one run: the first
 * keeps the merged label and item ids, the rest are dropped, so "found N" does not repeat.
 */
export function maskMemoryRuns<T extends RunLike>(messages: T[], labelFor: (step: MemoryStep) => string): T[] {
  const out: T[] = [];
  let searchRun: { index: number; steps: MemoryStep[] } | null = null;
  const mask = (message: T, step: MemoryStep): T => {
    const label = labelFor(step);
    const toolKey = asObject(message.payload).tool_key;
    return {
      ...message,
      text: label,
      reasoning: "",
      payload: typeof toolKey === "string" ? { tool_key: toolKey, redacted: true } : { redacted: true },
      raw: {
        ...(message.raw ?? {}),
        message: label,
        thought: label,
        intermediate_steps: label,
        // Ids only (never text), and only where a search has items to list.
        ...(step.op === "search" && step.state === "done" && step.itemIds.length ? { memory_item_ids: step.itemIds } : {}),
      },
    };
  };
  for (const message of messages) {
    if (!isMemoryRun(message)) {
      searchRun = null;
      out.push(message);
      continue;
    }
    const step = memoryRunStep(message);
    // A search called without a query searched nothing: drop the run.
    if (step.state === "skipped") continue;
    if (step.op !== "search") {
      searchRun = null;
      out.push(mask(message, step));
      continue;
    }
    if (searchRun) {
      searchRun.steps.push(step);
      out[searchRun.index] = mask(out[searchRun.index], mergeMemorySearchSteps(searchRun.steps));
      continue;
    }
    searchRun = { index: out.length, steps: [step] };
    out.push(mask(message, step));
  }
  return out;
}

/**
 * A memory tool event as persisted or streamed: tool input and output are each
 * replaced by `{redacted: true, op, item_ids}`. Recognised by name too, so an
 * in-flight call never shows its arguments.
 */
export function isMemoryToolEvent(call: { tool_name?: string | null; args?: unknown; results?: unknown }): boolean {
  return MEMORY_TOOL_NAMES.has(call.tool_name || "")
    || asObject(call.args).redacted === true || asObject(call.results).redacted === true;
}
