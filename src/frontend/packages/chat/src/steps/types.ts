/** One tool call of an answer, live or stored. */
export interface AgentToolCall {
  tool_call_id: string;
  tool_name: string;
  display_name?: string;
  /** "knowledge", "web" or "tool"; anything else is classified by name. */
  tool_type?: string;
  /** Complete step wording from the host (e.g. a deleted tool); replaces the generated label. */
  title?: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- tool arguments have no fixed shape
  args?: Record<string, any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- tool results have no fixed shape
  results?: any;
  error?: string | null;
  failure_info?: unknown;
  /** True while the backend is still running this tool (no `end` event seen yet). */
  inflight?: boolean;
}

/** Thinking and tool calls in arrival order. Hosts may carry text events in the same list; they are not steps. */
export type StepEvent =
  | { type: 'thinking'; content: string }
  | ({ type: 'tool_call' } & AgentToolCall)
  | { type: 'text'; content: string };
