import type { WorkflowNode, WorkflowNodeParam } from '@/types/flow';

type ToolNode = WorkflowNode & { is_preset?: boolean | number; tool_key?: string };

export function isImageGeneration(node: ToolNode) {
    return node.type === 'tool' && (node.is_preset === true || node.is_preset === 1) &&
        (node.tool_key === 'image_generation' || node.tool_key === 'dalle_image_generator');
}

// Existing workflows keep their text output and saved references. A blank editor
// selection means no binding, distinct from a bound variable resolving to no images.
export function ensureImageParameters(node: ToolNode) {
    if (!isImageGeneration(node)) return;
    const input = node.group_params.find(group => group.params.some(param => param.key === 'query'));
    const output = node.group_params.find(group => group.params.some(param => param.key === 'output'));
    if (!input || !output) return;
    const reference = input.params.find(param => param.key === 'image_refs');
    const picker: WorkflowNodeParam = {
        key: 'image_refs', type: 'user_question', label: 'true', help: 'true',
        value: Array.isArray(reference?.value) ? reference.value : [], required: false,
    };
    if (reference) {
        Object.assign(reference, picker);
        // The generic tool smoke test only takes text values, never runtime file references.
        delete reference.test;
    } else input.params.push(picker);
    if (!output.params.some(param => param.key === 'result_images')) {
        output.params.push({ key: 'result_images', type: 'var', global: 'key', label: 'true', value: '' });
    }
}

export function upstreamNodes(nodeId: string, edges: { source: string; target: string }[]) {
    const found = new Set<string>();
    const queue = [nodeId];
    while (queue.length) {
        const target = queue.pop();
        for (const edge of edges) {
            if (edge.target !== target || found.has(edge.source) || edge.source === nodeId) continue;
            found.add(edge.source);
            queue.push(edge.source);
        }
    }
    return found;
}
