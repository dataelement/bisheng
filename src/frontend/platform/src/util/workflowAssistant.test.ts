import { expect, it } from 'vitest';
import type { WorkflowNode } from '@/types/flow';
import { ensureAssistantRuntimeParameters } from './workflowAssistant';

it('upgrades existing nodes without replacing models or bindings and exposes per-output deliverables', () => {
    const node: WorkflowNode = { id: 'agent_1', name: 'Agent', description: '', type: 'agent', group_params: [{ params: [
        { key: 'model_id', type: 'agent_model', value: '3' },
        { key: 'output', type: 'var', value: [{ key: 'result', label: 'Result' }] },
    ] }] };
    ensureAssistantRuntimeParameters(node);
    ensureAssistantRuntimeParameters(node);
    const params = node.group_params.flatMap(group => group.params);
    expect(params.filter(param => param.key === 'skill_bindings')).toHaveLength(1);
    expect(params.find(param => param.key === 'model_id')?.value).toBe('3');
    const expression = params.find(param => param.key === 'output')?.global?.replace('code:', '');
    expect(new Function('value', `return ${expression}`)([{ key: 'result', label: 'Result' }])).toEqual([
        { label: 'Result', value: 'result' }, { label: 'Result_deliverables', value: 'result_deliverables' },
    ]);
    expect(new Function('value', `return ${expression}`)([])).toEqual([
        { label: 'output', value: 'output' }, { label: 'output_deliverables', value: 'output_deliverables' },
    ]);
});
