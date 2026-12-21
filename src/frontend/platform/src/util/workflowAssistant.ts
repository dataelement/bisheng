import type { WorkflowNode } from '@/types/flow';

/** Add optional runtime fields without changing saved model/tool selections. */
export function ensureAssistantRuntimeParameters(node: WorkflowNode) {
    if (node.type !== 'agent') return;
    const params = node.group_params.flatMap(group => group.params);
    if (!params.some(param => param.key === 'skill_bindings')) {
        node.group_params.splice(Math.max(0, node.group_params.length - 1), 0, { name: 'skills', params: [
            { key: 'skill_bindings', type: 'assistant_skills', label: 'true', value: [] },
            { key: 'input_files', type: 'user_question', label: 'true', help: 'true', value: [], test: 'var' },
        ] });
    }
    const output = params.find(param => param.key === 'output');
    if (output) output.global = "code:(value.length ? value : [{ label: 'output', key: 'output' }]).flatMap(el => [{ label: el.label, value: el.key }, { label: el.label + '_deliverables', value: el.key + '_deliverables' }])";
}
