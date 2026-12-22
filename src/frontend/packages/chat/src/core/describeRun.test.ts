import { expect, it } from 'vitest';
import { createRunLabels, describeRun } from './describeRun';
import { normalizeHistory } from './normalizeHistory';

const options = { mode: 'assistant' as const, sessionKey: 'assistant-1', pageKey: 'first' };
const labels = createRunLabels(key => key);
const catalog = { tool_list: [{ tool_key: 'business_tool', name: 'Business tool' }] };

it.each([[], [{ id: 1, name: 'Another visible library' }]])('does not infer knowledge deletion from a filtered catalog', knowledge_list => {
  const run = normalizeHistory([{ category: 'knowledge', message: { tool_key: '99' } }], options)[0];
  expect(describeRun({ ...run, final: true }, { knowledge_list }, labels)).toEqual({
    title: `${labels.searched} ${labels.knowledgeHidden}`, unavailable: false,
  });
  expect(describeRun({ ...run, final: false }, { knowledge_list }, labels).title).toBe(`${labels.searching} ${labels.knowledgeHidden}`);
});

it.each(['ls', 'read_file', 'write_file', 'edit_file', 'glob', 'grep', 'bisheng_code_interpreter'])(
  'presents the built-in %s as available when it is absent from the selected tool catalog', key => {
    const run = normalizeHistory([{ category: 'tool', message: { tool_key: key } }], options)[0];
    expect(describeRun({ ...run, final: true }, catalog, labels)).toEqual({
      title: `${labels.used} shared:app_chat.run.builtinTools.${key}`, unavailable: false,
    });
  },
);

it('keeps the running phase and an authorized custom tool name', () => {
  const run = normalizeHistory([{ category: 'tool', message: { tool_key: 'read_file' } }], options)[0];
  expect(describeRun({ ...run, final: false }, catalog, labels)).toEqual({
    title: `${labels.using} shared:app_chat.run.builtinTools.read_file`, unavailable: false,
  });
  expect(describeRun({ ...run, final: true }, { tool_list: [{ tool_key: 'read_file', name: 'Authorized file tool' }] }, labels)).toEqual({
    title: `${labels.used} Authorized file tool`, unavailable: false,
  });
});

it('does not treat unrelated tools or a workflow with the same identifier as built-ins', () => {
  const tool = normalizeHistory([{ category: 'tool', message: { tool_key: 'read_file_custom' } }], options)[0];
  expect(describeRun(tool, catalog, labels)).toEqual({ title: labels.toolDeleted, unavailable: true });
  const flow = normalizeHistory([{ category: 'flow', message: { tool_key: 'read_file' } }], options)[0];
  expect(describeRun(flow, { flow_list: [{ id: 'other', name: 'Other flow' }] }, labels)).toEqual({ title: labels.flowDeleted, unavailable: true });
});
