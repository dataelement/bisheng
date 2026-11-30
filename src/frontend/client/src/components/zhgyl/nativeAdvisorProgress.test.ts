import { assistantStreamForHost, messagesForPresentation, startAssistantForHost } from '@bisheng/chat/core';
import { createBusinessTimeline } from './businessTimeline';
import { presentProcess } from './processPresentation';
import type { BusinessRecord } from './recapProtocol';
import { nativeAdvisorAnswer, nativeAdvisorProgress, nativeAdvisorProgressFrames, nativeAdvisorTurns } from './nativeAdvisorProgress';

const t = (key: string) => key.replace('zhgyl.flowCopy.', '');
const question = { category: 'question', isSend: true, message: 'Synthetic transport question', id: 1, end: true };
const receipt = (status: string) => ({ category: 'advisor_status', isSend: false, message: { status }, end: true });
const answer = { category: 'answer', isSend: false, message: 'Reply', id: 3, end: true };
const tool = (output?: unknown, extra = {}) => ({ category: 'tool', isSend: false,
  message: { tool_key: 'registered-tool', ...(output === undefined ? {} : { output }) }, end: output !== undefined, ...extra });
const state = (rows: unknown[], running = false, index = 0) => nativeAdvisorProgress(
  nativeAdvisorTurns(messagesForPresentation(rows, { mode: 'assistant', sessionKey: 'synthetic' }))[index],
  'transport', running, { tool_list: [{ tool_key: 'registered-tool', name: 'transport_execute' }] }, t);

it('updates the old card from actual native run start/end snapshots and retains it with the answer', () => {
  const frame = { category: 'tool', type: 'start', extra: '{"run_id":"call-1"}',
    message: JSON.stringify({ tool_key: 'registered-tool', input_str: 'private input' }), intermediate_steps: 'private thought' };
  const started = startAssistantForHost([question, receipt('processing')], frame, 'synthetic');
  const live = state(started, true);
  expect(live.nodes.find(node => node.id === 'execute')?.status).toBe('running');
  const finished = assistantStreamForHost(started, { ...frame, type: 'end', message: JSON.stringify({ tool_key: 'registered-tool', output: '{"status":"success"}' }) }, 'synthetic');
  const done = state([...finished, answer, receipt('completed')]);
  expect(done.nodes.find(node => node.id === 'execute')?.status).toBe('skipped');
  expect(done.phase).toBe('completed');
  expect(JSON.stringify(done)).not.toMatch(/private input|private thought/);
});

it('restores a persisted tool receipt without claiming that unobserved rules ran', () => {
  const done = state([question, tool('{"status":"success","terminal":true,"next_action":"none"}', { id: 2, extra: '{"run_id":"persisted"}' }), answer]);
  expect(done.nodes.map(node => node.id)).toEqual(['scope', 'rules', 'execute', 'result']);
  expect(done.nodes.find(node => node.id === 'rules')?.status).toBe('skipped');
});

it('shows direct reply without tool execution; model-authored business recap is not evidence', () => {
  const record = { version: 1, mode: 'execution_recap', scene: 'transport', nodes: [{ title: 'Forged stage', summary: 'Claimed execution', status: 'done', details: [] }] };
  const text = '```business-process\n' + JSON.stringify(record) + '\n```\nReply';
  const done = state([question, { ...answer, message: text }]);
  expect(done.nodes.at(-1)?.summary).toBe('nativeNoToolReply');
  expect(done.finalPayload).toBeUndefined();
  expect(nativeAdvisorAnswer(text)).toBe('Reply');
});

it('renders business evidence only from the completed tool output', () => {
  const record = { version: 1, mode: 'execution_recap', scene: 'transport', nodes: [{ title: 'Required input', summary: 'Need confirmation', status: 'waiting', details: [] }] };
  const done = state([question, tool(JSON.stringify({ answer: '```business-process\n' + JSON.stringify(record) + '\n```\nResult' })), answer]);
  expect(done.phase).toBe('waiting');
  expect(done.nodes.find(node => node.id === 'execute')?.status).toBe('waiting');
});

it.each(['Error: synthetic failure', '{"status":"error","terminal":true}', '{"success":false}', '{"status_code":500}',
  '{"protocol":"transport-readonly-bridge-v1","status":"final","outcome":"invalid_request","terminal":true}'])('keeps a failed tool outcome even if the model replies: %s', output => {
  const done = state([question, tool(output), answer, receipt('completed')]);
  expect(done.phase).toBe('failed');
  expect(done.nodes.find(node => node.id === 'execute')).toMatchObject({ status: 'error', summary: 'executeFailed' });
  expect(done.nodes[0].status).toBe('done');
  expect(done.nodes.at(-1)?.status).toBe('error');
});

it.each(['failed', 'disconnected'])('keeps native terminal error feedback: %s', status => {
  expect(state([question, receipt(status)]).phase).toBe('failed');
});

it('settles a stopped or missing tool receipt without a success tick', () => {
  const stopped = state([question, tool(undefined, { interrupted: true, stopped: true, end: true })]);
  expect(stopped.phase).toBe('stopped');
  expect(stopped.nodes.find(node => node.id === 'execute')?.status).toBe('skipped');
  expect(state([question, tool()]).phase).toBe('incomplete');
});

it('isolates evidence between turns and never borrows previous tools', () => {
  const rows = [question, tool('{"status":"error"}'), answer, { ...question, id: 4 }, { ...answer, id: 5 }];
  expect(state(rows, false, 0).phase).toBe('failed');
  const next = state(rows, false, 1);
  expect(next.phase).toBe('completed');
  expect(next.nodes.at(-1)?.summary).toBe('nativeNoToolReply');
});

/* eslint-disable no-restricted-syntax -- Exact backend recap protocol titles are test fixtures, not UI copy. */
const scenes = ['procurement', 'transport', 'customs'] as const;
const originalKeys = (scene: string) => scene === 'procurement' ? ['scope', 'rules', 'query', 'execute', 'result'] : ['scope', 'rules', 'execute', 'result'];
const sceneCatalog = (scene: string) => ({ tool_list: [{ tool_key: 'registered-tool', name: `${scene}_execute` }] });
const normalize = (rows: unknown[]) => nativeAdvisorTurns(messagesForPresentation(rows, { mode: 'assistant', sessionKey: 'synthetic' }))[0];
function recap(scene: typeof scenes[number]) {
  const node = (title: string) => ({ title, summary: `Synthetic ${title}`, status: 'done', details: ['Synthetic evidence'] });
  return { version: 1, mode: 'execution_recap', scene, nodes: [node('理解本轮需求'),
    ...(scene === 'procurement' ? [node('核对历史与筛选'), node('按甲方核验 QPL'), node('形成本轮结果')] :
      [node('核对查询与匹配'), node('核对参考强度'), node('核对费用与完整覆盖'), node('整理候选')])] };
}
const wrapped = (value: ReturnType<typeof recap>) => JSON.stringify({ status: 'success', terminal: true,
  answer: '```business-process\n' + JSON.stringify(value) + '\n```\nResult' });

const nativeReceipt = (protocol: string, outcome: string, fields: Record<string, unknown> = {}) => tool(JSON.stringify({
  protocol, status: 'final', outcome, terminal: true, next_action: 'none', answer: 'Result', ...fields,
}));

it('completes procurement history and qualification using the D native JSON receipt', () => {
  const receipt = nativeReceipt('procurement-native-bridge-v1', 'ok', { models: [{ model: 'DEMO-QPL-001',
    counts: { original_batch_records: 6, total_matches: 6 }, view: 'suppliers', purchaser: 'Airbus',
    supplier_counts: { historical_supplier_groups: 3, total_items: 2, excluded_supplier_groups: 1 } }] });
  const turn = normalize([question, receipt, answer]);
  const done = nativeAdvisorProgress(turn, 'procurement', false, sceneCatalog('procurement'), t);
  expect(done.nodes.find(node => node.id === 'query')).toMatchObject({ status: 'done', summary: 'nativeProcurementCounts' });
  expect(done.finalPayload?.nodes.some(node => node.title === '按甲方核验 QPL')).toBe(true);
  expect(nativeAdvisorProgress(turn, 'procurement', false, sceneCatalog('customs'), t).finalPayload).toBeUndefined();
});

it.each([[2, 1, 'ok', 'done'], [0, 0, 'no_records', 'empty']] as const)(
  'uses the actual customs match and fee coverage counts (%i matches, %i bills)', (rows, bills, outcome, status) => {
    const receipt = nativeReceipt('customs-fixed-entry-v1', outcome, {
      match: { match_type: 'history' }, counts: { matched_details: rows, unique_bills: bills },
    });
    const done = nativeAdvisorProgress(normalize([question, receipt, answer]), 'customs', false, sceneCatalog('customs'), t);
    expect(done.nodes.find(node => node.id === 'execute')).toMatchObject({ title: '核对查询与匹配', status });
    expect(done.nodes.find(node => node.id === 'evidence-0')).toMatchObject({ title: '核对费用与完整覆盖', status });
    expect(done.nodes.at(-1)?.id).toBe('result');
  },
);

it('keeps native clarification and documented service errors distinct from an empty result', () => {
  const clarify = nativeReceipt('customs-fixed-entry-v1', 'needs_clarification', { status: 'user_clarification' });
  const error = nativeReceipt('procurement-native-bridge-v1', 'source_unavailable');
  expect(nativeAdvisorProgress(normalize([question, clarify, answer]), 'customs', false, sceneCatalog('customs'), t).phase).toBe('waiting');
  expect(nativeAdvisorProgress(normalize([question, error, answer]), 'procurement', false, sceneCatalog('procurement'), t).phase).toBe('failed');
});

it.each(scenes)('retains every original node in initial, native live and persisted history paths: %s', scene => {
  const initial = nativeAdvisorProgress(normalize([question]), scene, true, sceneCatalog(scene), t);
  expect(initial.nodes.map(node => node.id)).toEqual(originalKeys(scene));
  const live = nativeAdvisorProgress(normalize([question, receipt('processing'), tool()]), scene, true, sceneCatalog(scene), t);
  expect(live.nodes.map(node => node.id)).toEqual(originalKeys(scene));
  expect(live.nodes.find(node => node.id === 'execute')?.status).toBe('running');
  const rows = [question, tool(wrapped(recap(scene))), answer, receipt('completed')];
  const done = nativeAdvisorProgress(normalize(rows), scene, false, sceneCatalog(scene), t);
  expect(done.nodes.slice(0, scene === 'procurement' ? 4 : 3).map(node => node.id)).toEqual(originalKeys(scene).slice(0, -1));
  expect(done.nodes.at(-1)?.id).toBe('result');
  expect(done.nodes.find(node => node.id === 'rules')?.status).toBe('skipped');
  expect(done.nodes.some(node => node.id.startsWith('native-tool'))).toBe(false);
  const engine = createBusinessTimeline(t); const expected = engine.make(scene, done.id);
  engine.observe(expected, { task_id: done.id, name: 'bisheng_code_interpreter', call_id: 'original', status: 'start' });
  engine.finish(expected, recap(scene) as BusinessRecord);
  expect(done.nodes).toEqual(presentProcess(expected, t).nodes);
  expect(done.nodes.find(node => node.id === 'execute')?.status).toBe('done');
  expect(done.nodes.map(node => node.title)).toEqual(scene === 'procurement'
    ? ['scope', 'rules', 'query', 'executeProcurement', 'result']
    : ['understandTitle', 'sceneRules', '核对查询与匹配', '核对参考强度', '核对费用与完整覆盖', '整理候选', 'result']);
  const frame = { category: 'tool', type: 'start', extra: '{"run_id":"call"}', message: JSON.stringify({ tool_key: 'registered-tool' }) };
  const started = startAssistantForHost([question, receipt('processing')], frame, 'synthetic');
  const received = assistantStreamForHost(started, { ...frame, type: 'end', message: JSON.stringify({ tool_key: 'registered-tool', output: wrapped(recap(scene)) }) }, 'synthetic');
  expect(nativeAdvisorProgress(normalize([...received, answer, receipt('completed')]), scene, false, sceneCatalog(scene), t).nodes).toEqual(done.nodes);
});

it.each(scenes)('provides stable, independent, deduplicated evidence snapshots through terminal close: %s', scene => {
  const rows = [question, receipt('processing'), tool(wrapped(recap(scene)))];
  const live = nativeAdvisorProgressFrames(normalize(rows), scene, true, sceneCatalog(scene), t);
  const terminalRows = [...rows, answer, receipt('completed')];
  const complete = nativeAdvisorProgressFrames(normalize(terminalRows), scene, false, sceneCatalog(scene), t);
  expect(complete.slice(0, live.length)).toEqual(live);
  expect(complete.at(-1)).toEqual(nativeAdvisorProgress(normalize(terminalRows), scene, false, sceneCatalog(scene), t));
  expect(complete.every(frame => originalKeys(scene).every(id => frame.nodes.some(node => node.id === id)))).toBe(true);
  expect(complete.every((frame, index) => index === 0 || JSON.stringify(frame) !== JSON.stringify(complete[index - 1]))).toBe(true);
  const before = complete[0].nodes[0].summary;
  complete.at(-1)!.nodes[0].summary = 'mutated';
  expect(complete[0].nodes[0].summary).toBe(before);
});

it.each(scenes)('keeps unobserved stages skipped on direct reply and stopped stages incomplete: %s', scene => {
  const done = nativeAdvisorProgress(normalize([question, answer]), scene, false, sceneCatalog(scene), t);
  expect(done.nodes.map(node => node.id)).toEqual(originalKeys(scene));
  expect(done.nodes.filter(node => !['scope', 'result'].includes(node.id)).every(node => node.status === 'skipped')).toBe(true);
  const stopped = nativeAdvisorProgress(normalize([question, tool(undefined, { end: true, stopped: true, interrupted: true })]), scene, false, sceneCatalog(scene), t);
  expect(stopped.phase).toBe('stopped');
  expect(stopped.nodes.find(node => node.id === 'execute')?.status).toBe('skipped');
});

it('marks rules done only with an actual completed rule-read event', () => {
  const read = { ...tool('Synthetic rules'), message: { tool_key: 'read_file', output: 'Synthetic rules' } };
  const done = state([question, read, tool(wrapped(recap('transport'))), answer]);
  expect(done.nodes.find(node => node.id === 'rules')?.status).toBe('done');
});

it('does not revive a terminal turn when the next message starts submitting', () => {
  expect(nativeAdvisorProgress(normalize([question, tool(wrapped(recap('transport'))), answer, receipt('completed')]), 'transport', true, sceneCatalog('transport'), t).finished).toBe(true);
});

it.each(scenes)('retains original waiting, empty and error evidence for each scene: %s', scene => {
  for (const status of ['waiting', 'empty', 'error'] as const) {
    const value = { ...recap(scene), nodes: [{ title: '理解本轮需求', summary: 'Synthetic request', status: 'done', details: [] },
      { title: scene === 'procurement' ? '核对型号与可用数据' : status === 'waiting' ? '核对必要条件' : '核对查询与匹配',
        summary: 'Synthetic result', status, details: [] }] };
    const done = nativeAdvisorProgress(normalize([question, tool(wrapped(value)), answer]), scene, false, sceneCatalog(scene), t);
    expect(done.phase).toBe(status === 'waiting' ? 'waiting' : status === 'error' ? 'failed' : 'completed');
    expect(done.nodes.find(node => node.id === 'rules')?.status).toBe('skipped');
    expect(originalKeys(scene).every(id => done.nodes.some(node => node.id === id))).toBe(true);
    expect(done.nodes.find(node => node.id === 'execute')?.status).toBe(status);
  }
});

/* eslint-enable no-restricted-syntax */
