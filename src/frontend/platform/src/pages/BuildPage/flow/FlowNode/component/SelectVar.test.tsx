import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import SelectVar from './SelectVar';
import VarSelectItem from './VarSelectItem';

const flow = vi.hoisted(() => ({ nodes: [] as unknown[] }));
vi.mock('../../flowStore', () => ({ default: () => ({ flow }) }));
vi.mock('../flowNodeStore', () => ({ useUpdateVariableState: () => [null] }));
vi.mock('../NodeLogo', () => ({ default: () => null }));
vi.mock('@/util/flowUtils', () => ({ isVarInFlow: () => '', updateVariableName: vi.fn() }));

afterEach(cleanup);

function dialogNode(id: string, enabled = true, mode = 'extract_text', accept = ['file']) {
    return { id, data: { id, name: id, type: 'input', tab: { value: 'dialog_input' }, group_params: [
        { params: [{ key: 'user_input', global: 'key' }] },
        { groupKey: 'inputfile', params: [
            { key: 'user_input_file', value: enabled },
            { key: 'dialog_file_accept', value: accept },
            { key: 'file_parse_mode', value: mode },
            { key: 'dialog_file_paths', global: 'key' },
            { key: 'dialog_files_content', global: 'key' },
            { key: 'dialog_image_files', global: 'key' },
        ] },
    ] } };
}

function formNode(global = 'item:form_input') {
    return { id: 'input_form', data: { id: 'input_form', name: 'Input form', type: 'input', tab: { value: 'form_input' }, group_params: [
        { params: [{ key: 'form_input', global, value: [
            { type: 'text', key: 'question', file_path: 'not_a_file' },
            { type: 'select', key: 'category', file_path: 'not_a_file_either' },
            { type: 'file', key: 'document', file_path: 'document_paths', file_content: 'document_text', file_type: ['file'], file_parse_mode: ['extract_text'] },
            { type: 'file', key: 'photo', file_path: 'photo_paths', image_file: 'photo_images', file_type: ['image'], file_parse_mode: ['keep_raw'] },
        ] }] },
        { params: [{ key: 'extra_variable', global: 'key' }] },
    ] } };
}

const otherNode = { id: 'llm_1', data: { id: 'llm_1', name: 'LLM', type: 'llm', group_params: [
    { params: [{ key: 'output', global: 'key' }, { key: 'dialog_file_paths', global: 'key' }] },
] } };

function openFilePicker() {
    const onChange = vi.fn();
    render(<VarSelectItem nodeId="agent_1" inputFilePathsOnly
        data={{ key: 'input_files', value: [], varZh: {} }} i18nPrefix="node.agent.input_files."
        onChange={onChange} onOutPutChange={vi.fn()} onValidate={vi.fn()} onVarEvent={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    return onChange;
}

it.each(['extract_text', 'keep_raw'])('offers only enabled dialog input file paths in %s mode', (mode) => {
    flow.nodes = [dialogNode('input_dialog', true, mode), dialogNode('input_disabled', false), otherNode];
    const onChange = openFilePicker();
    const input = screen.getByTestId('flow-var-node-input_dialog');
    expect(screen.queryByTestId('flow-var-node-input_disabled')).not.toBeInTheDocument();
    expect(screen.queryByTestId('flow-var-node-llm_1')).not.toBeInTheDocument();
    fireEvent.mouseEnter(input);
    expect(screen.getByTestId('flow-var-item-dialog_file_paths')).toBeInTheDocument();
    for (const key of ['user_input', 'dialog_files_content', 'dialog_image_files']) {
        expect(screen.queryByTestId(`flow-var-item-${key}`)).not.toBeInTheDocument();
    }
    fireEvent.click(within(input).getByRole('checkbox'));
    expect(onChange).toHaveBeenLastCalledWith(['input_dialog.dialog_file_paths']);
});

it.each(['item:form_input', 'code:value.map(el => ({ label: el.key, value: el.key }))'])('limits form input multi-select to original file addresses with %s metadata', (global) => {
    flow.nodes = [formNode(global), otherNode];
    const onChange = openFilePicker();
    const input = screen.getByTestId('flow-var-node-input_form');
    fireEvent.mouseEnter(input);
    expect(screen.getByTestId('flow-var-item-document_paths')).toBeInTheDocument();
    expect(screen.getByTestId('flow-var-item-photo_paths')).toBeInTheDocument();
    for (const key of ['question', 'category', 'not_a_file', 'document_text', 'photo_images', 'extra_variable']) {
        expect(screen.queryByTestId(`flow-var-item-${key}`)).not.toBeInTheDocument();
    }
    fireEvent.click(within(input).getByRole('checkbox'));
    expect(onChange).toHaveBeenLastCalledWith(['input_form.document_paths', 'input_form.photo_paths']);
    fireEvent.click(within(screen.getByTestId('flow-var-item-document_paths')).getByRole('checkbox'));
    expect(onChange).toHaveBeenLastCalledWith(['input_form.photo_paths']);
});

it('preserves the LLM vision picker’s image-only choices', () => {
    flow.nodes = [dialogNode('input_dialog', true, 'keep_raw', ['image']), formNode(), otherNode];
    render(<SelectVar nodeId="llm_current" itemKey="images" findInputFile onSelect={vi.fn()}><span>Choose images</span></SelectVar>);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    expect(screen.queryByTestId('flow-var-node-llm_1')).not.toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-input_dialog'));
    expect(screen.getByTestId('flow-var-item-dialog_image_files')).toBeInTheDocument();
    expect(screen.queryByTestId('flow-var-item-dialog_file_paths')).not.toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-input_form'));
    expect(screen.getByTestId('flow-var-item-photo_images')).toBeInTheDocument();
    expect(screen.queryByTestId('flow-var-item-document_paths')).not.toBeInTheDocument();
});

it('preserves unrestricted variable selection for ordinary fields', () => {
    flow.nodes = [dialogNode('input_dialog'), otherNode];
    render(<VarSelectItem nodeId="agent_1" data={{ key: 'user_prompt', value: [] }} i18nPrefix="node.agent.user_prompt."
        onChange={vi.fn()} onOutPutChange={vi.fn()} onValidate={vi.fn()} onVarEvent={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    expect(screen.getByTestId('flow-var-node-llm_1')).toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-input_dialog'));
    expect(screen.getByTestId('flow-var-item-user_input')).toBeInTheDocument();
    expect(screen.getByTestId('flow-var-item-dialog_files_content')).toBeInTheDocument();
});

function imageNode(id: string, preset = true) {
    return { id, data: { id, name: id, type: 'tool', is_preset: preset, tool_key: 'image_generation', group_params: [
        { params: [{ key: 'result_images', global: 'key' }, { key: 'output', global: 'key' }] },
    ] } };
}

const agentNode = { id: 'agent_2', data: { id: 'agent_2', name: 'Agent', type: 'agent', group_params: [
    { params: [{ key: 'output', global: 'code:value', value: [{ key: 'photo', label: 'Photo' }] }] },
] } };

it('AC-12 orders reference bindings and excludes documents, self and non-preset tools', () => {
    flow.nodes = [dialogNode('input_images', true, 'keep_raw', ['image']), formNode(),
        imageNode('tool_1'), imageNode('custom', false), imageNode('self'), agentNode];
    const onChange = vi.fn();
    render(<VarSelectItem nodeId="self" data={{ key: 'image_refs', value: [] }} i18nPrefix="node.tool.image_refs."
        onChange={onChange} onOutPutChange={vi.fn()} onValidate={vi.fn()} onVarEvent={vi.fn()} />);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    for (const key of ['self', 'custom']) expect(screen.queryByTestId('flow-var-node-' + key)).toBeNull();
    for (const key of ['tool_1', 'input_images', 'input_form', 'agent_2']) {
        fireEvent.click(within(screen.getByTestId('flow-var-node-' + key)).getByRole('checkbox'));
    }
    expect(onChange).toHaveBeenLastCalledWith([
        'tool_1.result_images', 'input_images.dialog_image_files', 'input_form.photo_images', 'agent_2.photo_deliverables',
    ]);
});

it('AC-14 makes generated images and assistant deliveries available as upstream originals', () => {
    flow.nodes = [imageNode('tool_1'), agentNode];
    const onChange = openFilePicker();
    for (const key of ['agent_2', 'tool_1']) {
        fireEvent.click(within(screen.getByTestId('flow-var-node-' + key)).getByRole('checkbox'));
    }
    expect(onChange).toHaveBeenLastCalledWith(['agent_2.photo_deliverables', 'tool_1.result_images']);
});

it('AC-12 allows only delivered files in the output attachment selector', () => {
    flow.nodes = [imageNode('tool_1'), agentNode, formNode(), otherNode];
    const select = vi.fn();
    render(<SelectVar nodeId="output_1" itemKey="message" findInputFile="results" onSelect={select}><span>Files</span></SelectVar>);
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'ArrowDown' });
    expect(screen.queryByTestId('flow-var-node-input_form')).toBeNull();
    fireEvent.mouseEnter(screen.getByTestId('flow-var-node-tool_1'));
    expect(screen.queryByTestId('flow-var-item-output')).toBeNull();
    fireEvent.click(screen.getByTestId('flow-var-item-result_images'));
    expect(select).toHaveBeenCalledWith(expect.objectContaining({ id: 'tool_1' }),
        expect.objectContaining({ value: 'result_images' }), false);
});
