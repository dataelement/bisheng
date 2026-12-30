import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { getToolTree, isVarInFlow } from '@/util/flowUtils';
import VarSelectItem from './VarSelectItem';
import VarTextareaUploadItem from './VarTextareaUploadItem';

const flow = vi.hoisted(() => ({
    nodes: [] as unknown[],
    edges: [{ source: 'input_1', target: 'tool_1' }, { source: 'tool_1', target: 'output_1' }],
}));
vi.mock('../../flowStore', () => ({ default: () => ({ flow }) }));
vi.mock('../flowNodeStore', () => ({ useUpdateVariableState: () => [null] }));
vi.mock('../NodeLogo', () => ({ default: () => null }));
vi.mock('@/controllers/API/finetune', () => ({}));
vi.mock('@/controllers/API/workflow', () => ({}));
vi.mock('@/modals/UploadModal/upload', () => ({ uploadFileWithProgress: vi.fn() }));
afterEach(cleanup);

it('AC-12 binds input originals to the preset and sends generated images alongside a static file', () => {
    const source = { id: 'input_1', name: 'Input', type: 'input', tab: { value: 'dialog_input' }, group_params: [
        { groupKey: 'inputfile', params: [
            { key: 'user_input_file', value: true }, { key: 'dialog_file_accept', value: ['image'] },
            { key: 'dialog_image_files', global: 'key' },
        ] },
    ] };
    const node = getToolTree({ is_preset: 1, children: [{
        id: 3, name: 'Image generation', tool_key: 'image_generation',
        api_params: [{ name: 'query', required: true }, { name: 'image_refs', required: false }],
    }] }).children[0];
    node.id = 'tool_1';
    const output = { id: 'output_1', type: 'output', name: 'Send', group_params: [] };
    flow.nodes = [source, node, output].map(data => ({ id: data.id, data }));
    const refs = node.group_params[0].params[1];
    expect(refs.type).toBe('user_question');
    expect(refs.test).toBeUndefined();
    const change = vi.fn();
    const editor = render(<VarSelectItem nodeId={node.id} data={refs} i18nPrefix="node.tool.image_refs."
        onChange={change} onOutPutChange={vi.fn()} onValidate={vi.fn()} onVarEvent={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-input_1'));
    fireEvent.click(screen.getByTestId('flow-var-item-dialog_image_files'));
    expect(change).toHaveBeenCalledWith(['input_1.dialog_image_files']);
    editor.unmount();

    const existing = { name: 'template.pdf', path: 'static/template.pdf' };
    const data = { key: 'message', value: { msg: '', files: [existing] } };
    const save = vi.fn();
    render(<VarTextareaUploadItem nodeId={output.id} data={data} i18nPrefix="node.output.message."
        onChange={save} onValidate={vi.fn()} onVarEvent={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole('combobox', { name: 'sendFile' }), { key: 'ArrowDown' });
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-tool_1'));
    fireEvent.click(screen.getByTestId('flow-var-item-result_images'));
    expect(save).toHaveBeenCalledWith({ msg: '', files: [existing, { variable: 'tool_1.result_images' }] });
    expect(isVarInFlow('output_1', flow.nodes, 'tool_1.result_images', '')).toBe('');
    fireEvent.click(screen.getAllByRole('button', { name: 'removeFile' })[1]);
    expect(save).toHaveBeenLastCalledWith({ msg: '', files: [existing] });
});
