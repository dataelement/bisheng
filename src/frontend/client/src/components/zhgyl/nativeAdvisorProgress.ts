import { asRecord, parsePayload, type ChatMessage } from '@bisheng/chat/core';
import { createBusinessTimeline, recapFromAnswer, type ProcessState } from './businessTimeline';
import { readBusinessRecap, type BusinessRecord } from './recapProtocol';
import { presentProcess } from './processPresentation';
import { nativeAdvisorReceipt } from './nativeAdvisorReceipt';
import type { BusinessAdvisorScene } from './scenes';

type Copy = (key: string, options?: Record<string, unknown>) => string;
export interface NativeAdvisorTurn { key: string; question: ChatMessage; messages: ChatMessage[] }

/** Native history is ordered question → tool receipts / answer; no cross-turn evidence is borrowed. */
export function nativeAdvisorTurns(messages: ChatMessage[]): NativeAdvisorTurn[] {
  const turns: NativeAdvisorTurn[] = [];
  for (const message of messages) {
    if (message.kind === 'user') turns.push({ key: message.key, question: message, messages: [] });
    else turns.at(-1)?.messages.push(message);
  }
  return turns;
}

/** Read only bounded result fields. Never inspect intermediate_steps, thought or reasoning. */
function toolRecap(value: unknown, scene: BusinessAdvisorScene, tool: string, t: Copy, depth = 0): BusinessRecord | null {
  if (depth > 4 || typeof value === 'string' && value.length > 128000) return null;
  const fenced = recapFromAnswer(value, scene);
  if (fenced) return fenced;
  const record = asRecord(parsePayload(value));
  if (record.mode === 'execution_recap') {
    const parsed = readBusinessRecap(JSON.stringify(record), scene, 'language-business-process');
    if (parsed.kind === 'valid') return parsed.record;
  }
  const native = nativeAdvisorReceipt(record, scene, tool, t);
  if (native) return native;
  for (const field of ['answer', 'output', 'content', 'result', 'data', 'stdout']) {
    if (record[field] !== undefined) {
      const nested = toolRecap(record[field], scene, tool, t, depth + 1);
      if (nested) return nested;
    }
  }
  return null;
}

function failedOutput(output: unknown): boolean {
  if (typeof output === 'string' && /^\s*(Error:|Traceback\b)/i.test(output)) return true;
  const record = asRecord(parsePayload(output));
  const transportFailure = ['transport-readonly-bridge-v1', 'transport-fixed-entry-v1'].includes(String(record.protocol)) &&
    ['invalid_request', 'invalid_context', 'expired_context', 'execution_error', 'api_error', 'state_error', 'capacity', 'timeout', 'busy'].includes(String(record.outcome));
  return record.isError === true || record.success === false ||
    ['error', 'failed'].includes(String(record.status)) || Number(record.status_code) >= 400 || transportFailure;
}

type Engine = ReturnType<typeof createBusinessTimeline>;
const cloneState = (state: ProcessState): ProcessState => ({ ...state, nodes: state.nodes.map(node => ({ ...node, details: [...node.details] })), seen: new Set(state.seen) });

function nativeToolName(message: ChatMessage, catalogValue: unknown): string {
  const payload = asRecord(message.payload);
  const catalog = asRecord(catalogValue);
  const field = message.category === 'flow' ? 'flow_list' : message.category === 'knowledge' ? 'knowledge_list' : 'tool_list';
  const entries = Array.isArray(catalog[field]) ? catalog[field].map(asRecord) : [];
  const registered = entries.find(item => String(item[message.category === 'tool' ? 'tool_key' : 'id']) === String(payload.tool_key));
  return String(registered?.name || asRecord(payload.serialized).name || payload.tool_key || '');
}

/** Map actual native calls onto the original reducer; a wrapper call is not a rule-read event. */
function observeNative(engine: Engine, state: ProcessState, message: ChatMessage, catalog: unknown, status: 'start' | 'end') {
  const name = nativeToolName(message, catalog);
  const aliases: Record<string, string> = { procurement_execute: 'bisheng_code_interpreter', transport_execute: 'native_transport',
    customs_execute: 'customs_history', query_procurement_history: 'native_procurement' };
  const mapped = aliases[name] || name;
  const output = asRecord(message.payload).output;
  // Business wrappers return terminal=true on success too. Only the raw history API
  // uses the original api_json_saved/terminal query contract.
  const safeOutput = name === 'query_procurement_history' ? output : undefined;
  engine.observe(state, { task_id: state.id, name: mapped, call_id: String(asRecord(parsePayload(message.raw.extra)).run_id || message.key), status, output: safeOutput },
    { procurement: 'native_procurement', transport: 'native_transport' });
  if (state.nodes[0].status === 'running') { state.nodes[0].status = 'done'; state.nodes[0].summary = engine.c('entered', { scene: engine.c(state.scene) }); }
}

function progressFrames(turn: NativeAdvisorTurn, scene: BusinessAdvisorScene, running: boolean, catalog: unknown, t: Copy): ProcessState[] {
  const engine = createBusinessTimeline(t);
  const state = engine.make(scene, turn.key);
  state.nodes[0].summary = engine.c('submitting');
  const frames: ProcessState[] = [];
  const push = (value: ProcessState = state) => {
    const snapshot = presentProcess(cloneState(value), t);
    if (JSON.stringify(snapshot) !== JSON.stringify(frames.at(-1))) frames.push(snapshot);
  };
  push();
  const runs = turn.messages.filter(message => ['tool', 'flow', 'knowledge'].includes(message.category));
  const answers = turn.messages.filter(message => message.kind === 'answer' && (message.text || message.files.length));
  const status = String(asRecord(turn.messages.filter(message => message.category === 'advisor_status').at(-1)?.payload).status || '');
  const stopped = turn.messages.some(message => message.raw.stopped === true || message.raw.remark === 'break_answer');
  const active = running && !['completed', 'failed', 'disconnected'].includes(status) && !stopped;
  const interrupted = runs.some(message => message.raw.interrupted === true || !message.final && !active);
  let failed = status === 'failed' || status === 'disconnected';
  let recap: BusinessRecord | null = null;
  if (status || runs.length || answers.length) {
    engine.observe(state, { task_id: state.id, step_type: 'thinking', status: 'start' });
    push();
  }
  for (const message of runs) {
    observeNative(engine, state, message, catalog, 'start');
    push();
    const error = failedOutput(asRecord(message.payload).output);
    const incomplete = message.raw.interrupted === true || !message.final && !active;
    if (message.final && !incomplete) {
      recap = toolRecap(asRecord(message.payload).output, scene, nativeToolName(message, catalog), t) || recap;
      if (error) {
        failed = true;
        engine.stop(state, true);
        const execute = state.nodes.find(node => node.id === 'execute' && node.status === 'error');
        if (execute) execute.summary = engine.c('executeFailed');
      } else { observeNative(engine, state, message, catalog, 'end'); }
      push();
    }
  }
  const answerReturned = answers.some(message => message.final);
  if (recap && !stopped && !interrupted) {
    // The original finish + presentation own every node, label and ordering.
    // Never accept the model's answer-only recap as execution evidence.
    const errors = state.nodes.filter(node => node.status === 'error').map(node => ({ ...node, details: [...node.details] }));
    if (state.finished) state.finished = false;
    engine.finish(state, recap);
    if (failed) {
      errors.forEach(error => { const node = state.nodes.find(item => item.id === error.id); if (node) Object.assign(node, error); });
      state.finished = false;
      engine.stop(state, true);
    } else {
      const completed = cloneState(state);
      // This receipt state is the same prefix whether the outer runtime is still
      // answering or already closed. Only an observed pending answer is running.
      state.finished = false; state.phase = 'validating_result';
      const result = state.nodes.find(node => node.id === 'result');
      if (result && result.status === 'done') { result.status = 'running'; result.summary = engine.c('receiving'); }
      push();
      if (!active) Object.assign(state, completed);
    }
  } else if (failed) { engine.stop(state, true); }
  else if (stopped) { engine.stop(state, false); }
  else if (interrupted || !active && !answerReturned) {
    engine.stop(state, false); state.phase = 'incomplete';
    const result = state.nodes.find(node => node.id === 'result');
    if (result) result.summary = engine.c('nativeIncomplete');
  } else if (!active) {
    engine.reply(state, false);
    const result = state.nodes.find(node => node.id === 'result');
    if (result && !runs.length) result.summary = engine.c('nativeNoToolReply');
  }
  if (!recap && !failed && !stopped && !interrupted && !active && answerReturned) state.displaySummary = engine.c('nativeReplySummary');
  if (state.phase === 'incomplete') state.displaySummary = engine.c('nativeIncompleteSummary');
  push();
  // presentProcess intentionally derives the original summary; retain the truthful
  // direct-reply / missing-receipt summary without changing any original nodes.
  const final = frames[frames.length - 1];
  if (state.displaySummary) final.displaySummary = state.displaySummary;
  return frames;
}

/** Canonical original-design state, independent of any display scheduling. */
export function nativeAdvisorProgress(turn: NativeAdvisorTurn, scene: BusinessAdvisorScene, running: boolean, catalog: unknown, t: Copy): ProcessState {
  return progressFrames(turn, scene, running, catalog, t).at(-1)!;
}

/** Immutable evidence snapshots. No timestamps, delays, or invented tool events. */
export function nativeAdvisorProgressFrames(turn: NativeAdvisorTurn, scene: BusinessAdvisorScene, running: boolean, catalog: unknown, t: Copy): ProcessState[] {
  return progressFrames(turn, scene, running, catalog, t);
}

/** The verified tool record is rendered once by the turn card; keep prose in the bubble. */
export function nativeAdvisorAnswer(text: string): string {
  return text.replace(/^\s*```business(?:-process)?[^\n]*\r?\n[\s\S]*?\r?\n```[ \t]*(?:\r?\n|$)/, '');
}
