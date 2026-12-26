import { createRunLabels, messagesForPresentation } from "../core";
import { STOPPED_TOOL_NOTE } from "../core";
import { buildTurnItems } from "./turnItems";
import { expect, it } from 'vitest';

const labels = createRunLabels((key) => key);
const catalog = {
  tool_list: [{ tool_key: "get_time", name: "Get time" }],
  knowledge_list: [{ id: 7, name: "Policies" }],
  flow_list: [{ id: "f1", name: "Old flow", status: 1 }],
};
const question = { id: 1, category: "question", is_bot: false, message: "Hi" };
const answer = { id: 9, category: "answer", is_bot: true, message: "Done" };
const tool = (id: number, message: object, extra: object = {}) =>
  ({ id, category: "tool", is_bot: true, message: JSON.stringify(message), ...extra });

function build(rows: object[], { running = false, groupRuns = true } = {}) {
  const messages = messagesForPresentation(rows, { mode: groupRuns ? "assistant" : "workflow", sessionKey: "c" });
  return buildTurnItems(messages, { catalog, labels, running, groupRuns });
}
const processOf = (rows: object[], options = {}) => {
  const item = build(rows, options).find((entry) => entry.type === "process");
  if (item?.type !== "process") throw new Error("no process group");
  return item;
};

it("folds thinking and tool calls between two texts into one group, in order (AC-05)", () => {
  const items = build([
    question,
    { id: 2, category: "reasoning_answer", is_bot: true, message: "First thought" },
    tool(3, { tool_key: "get_time", input_str: '{"zone":"UTC"}', output: "12:00" }),
    { id: 4, category: "tool_call", is_bot: true, message: "{}" },
    tool(5, { tool_key: "get_time", output: "12:01" }),
    { ...answer, reasoning_log: "Last thought" },
  ]);
  expect(items.map((item) => item.type)).toEqual(["message", "process", "message"]);
  const group = items[1];
  if (group.type !== "process") throw new Error("no process group");
  expect(group.live).toBe(false);
  expect(group.events.map((event) => event.type)).toEqual(["thinking", "tool_call", "tool_call", "thinking"]);
  expect(group.events[1]).toMatchObject({ display_name: "Get time", title: undefined, args: { zone: "UTC" }, results: "12:00", error: null, inflight: false });
});

it("starts a new group after text the assistant wrote before a tool call", () => {
  const items = build([question, { ...answer, id: 2, message: "Let me check." }, tool(3, { tool_key: "get_time", output: "1" }), answer]);
  expect(items.map((item) => item.type)).toEqual(["message", "message", "process", "message"]);
});

it("keeps the last group open only while the round runs and no answer has started", () => {
  const running = [question, tool(3, { tool_key: "get_time", input_str: "{}" }, { end: false })];
  expect(processOf(running, { running: true })).toMatchObject({ live: true, events: [{ inflight: true }] });
  expect(processOf([...running, { ...answer, message: "", end: false }], { running: true }).live).toBe(true);
  expect(processOf([...running, { ...answer, message: "D", end: false }], { running: true }).live).toBe(false);
  expect(processOf(running).live).toBe(false);
});

it("shows a failed tool with its reason and keeps the answer (AC-07)", () => {
  const items = build([question, tool(3, { tool_key: "get_time", output: "Error: timed out" }), answer]);
  expect(items[1]).toMatchObject({ events: [{ error: "timed out", results: null, display_name: "Get time" }] });
  expect(items[2]).toMatchObject({ type: "message", message: { text: "Done" } });
});

it("marks an interrupted tool as stopped, not failed, and keeps a stopped answer without text (AC-07)", () => {
  const items = build([
    question,
    tool(3, { tool_key: "get_time", input_str: "{}" }, { interrupted: true, end: true }),
    { id: "tmp-stop", category: "stream_msg", is_bot: true, message: "", end: true, stopped: true },
  ]);
  expect(items[1]).toMatchObject({ events: [{ error: STOPPED_TOOL_NOTE, inflight: false, display_name: "Get time" }] });
  expect(items[2]).toMatchObject({ type: "message", message: { raw: { stopped: true } } });
});

it("keeps the wording for deleted tools, offline workflows and hidden knowledge (AC-06)", () => {
  const events = processOf([
    question,
    tool(3, { tool_key: "gone", output: "x" }),
    { ...tool(4, { tool_key: "f1", output: "x" }), category: "flow" },
    { ...tool(5, { tool_key: "99", output: "<file_title>a</file_title>" }), category: "knowledge" },
  ]).events;
  expect(events.map((event) => event.type === "tool_call" && event.title)).toEqual([
    labels.toolDeleted, `Old flow ${labels.offline}`, `${labels.searched} ${labels.knowledgeHidden}`,
  ]);
});

it("reads knowledge sources when tagged and shows the raw output when not", () => {
  const knowledge = (output: string) =>
    processOf([question, { ...tool(3, { tool_key: "7", output }), category: "knowledge" }]).events[0];
  expect(knowledge(JSON.stringify(["<knowledge_base_name>Policies</knowledge_base_name>"]))).toMatchObject({ tool_type: "knowledge", title: undefined });
  expect(knowledge("[]")).toMatchObject({ tool_type: "knowledge" });
  expect(knowledge("plain answer")).toMatchObject({ tool_type: "tool", title: `${labels.searched} Policies`, results: "plain answer" });
});

it("reads the input from the log when the live end frame has the output only", () => {
  const events = processOf([question, tool(3, { tool_key: "get_time", output: "1" }, { thought: 'Tool input: \n\n{"zone":"UTC"}\n\n\n\nTool output:\n\n  1' })]).events;
  expect(events[0]).toMatchObject({ args: { zone: "UTC" }, results: "1" });
});

it("passes memory runs on without memory text (AC-06)", () => {
  const redacted = JSON.stringify({ redacted: true, op: "remember", item_ids: ["m1"], ok: true });
  const events = processOf([question, tool(3, { tool_key: "memory_write", input_str: redacted, output: redacted })]).events;
  expect(events[0]).toMatchObject({ tool_name: "memory_write", results: { op: "remember", ok: true }, error: null });
});

it("keeps attachments of a step and an answer that only carries a warning", () => {
  const items = build([
    question,
    { ...tool(3, { tool_key: "get_time", output: "1" }), files: [{ file_id: "a", file_name: "a.csv", file_url: "/a" }] },
    { ...answer, message: "", extra: JSON.stringify({ runtime_warnings: ["A file was skipped"] }) },
  ]);
  expect(items[1]).toMatchObject({ withFiles: [{ files: [{ name: "a.csv" }] }] });
  expect(items[2]).toMatchObject({ type: "message" });
});

it("leaves workflow run rows and output order alone (AC-09)", () => {
  const items = build([
    question,
    { id: 2, category: "node_run", is_bot: true, message: { name: "Node" } },
    { id: 3, category: "output_msg", is_bot: true, message: { msg: "One" } },
    { id: 4, category: "output_msg", is_bot: true, message: { msg: "Two" } },
  ], { groupRuns: false });
  expect(items.map((item) => item.type === "message" && item.message.kind)).toEqual(["user", "run", "answer", "answer"]);
});
