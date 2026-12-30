import { expect, it } from 'vitest';
import type { WorkflowNode } from '@/types/flow';
import { ensureImageParameters, upstreamNodes } from './workflowImage';

function tool(tool_key: string, is_preset: number) {
    const node: WorkflowNode = {
        id: 'tool_1', name: 'image', description: '', type: 'tool',
        group_params: [
            { params: [{ key: 'query', type: 'var_textarea', value: 'sunrise', required: true }] },
            { params: [{ key: 'output', type: 'var', global: 'key', value: '' }] },
        ],
    };
    return { ...node, tool_key, is_preset };
}

it.each(['image_generation', 'dalle_image_generator'])('AC-05/12 upgrades %s without affecting an existing prompt or binding', key => {
    const node = tool(key, 1);
    ensureImageParameters(node);
    const [input, output] = node.group_params;
    expect(input.params[1]).toMatchObject({ key: 'image_refs', required: false, value: [] });
    input.params[1].value.push('input_1.dialog_image_files');
    ensureImageParameters(node);
    expect(input.params.map(param => param.value)).toEqual(['sunrise', ['input_1.dialog_image_files']]);
    expect(output.params.map(param => param.key)).toEqual(['output', 'result_images']);
});

it('AC-03 leaves same-named custom and MCP tools untouched', () => {
    for (const preset of [0, 2]) {
        const node = tool('image_generation', preset);
        ensureImageParameters(node);
        expect(node).toEqual(tool('image_generation', preset));
    }
});

it('AC-14 limits variable selection to upstream nodes, including nested predecessors', () => {
    const edges = [{ source: 'input', target: 'generator' }, { source: 'generator', target: 'layout' },
        { source: 'layout', target: 'output' }, { source: 'layout', target: 'generator' }];
    expect([...upstreamNodes('layout', edges)]).toEqual(['generator', 'input']);
});
