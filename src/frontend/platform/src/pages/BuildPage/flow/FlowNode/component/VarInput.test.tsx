import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import VarInput from './VarInput';

vi.mock('../../flowStore', () => ({
    default: () => ({
        flow: {
            nodes: [{ data: {
                id: 'start',
                type: 'start',
                name: 'Start',
                group_params: [{ params: [{ key: 'user_info', global: 'key' }] }],
            } }],
        },
    }),
}));
vi.mock('../flowNodeStore', () => ({ useUpdateVariableState: () => [null] }));
vi.mock('../NodeLogo', () => ({ default: () => null }));
vi.mock('@/util/flowUtils', () => ({ isVarInFlow: () => '', updateVariableName: vi.fn() }));
vi.mock('@bisheng/ui', () => ({ Button: () => null, Checkbox: () => null, Tooltip: () => null }));
vi.mock('bisheng-icons', () => ({ Outlined: { Right: () => null } }));
vi.mock('@/pages/BuildPage/flow/FlowTooltip', () => ({ FlowTooltip: () => null }));

afterEach(() => {
    window.getSelection()?.removeAllRanges();
    cleanup();
});

const currentTime = '{{#start.current_time#}}';
const userInfo = '{{#start.user_info#}}';

function renderEditor(value: string) {
    const onChange = vi.fn();
    const { container } = render(<VarInput
        mini nodeId="input" itemKey="message" value={value}
        paramItem={{ varZh: { 'start.current_time': 'Start/current_time' } }}
        onChange={onChange}
    />);
    const editor = container.querySelector<HTMLDivElement>('.bisheng-richtext')!;
    return { editor, onChange };
}

function placeCaret(node: Node, offset: number) {
    const range = document.createRange();
    range.setStart(node, offset);
    range.collapse(true);
    const selection = window.getSelection()!;
    selection.removeAllRanges();
    selection.addRange(range);
}

function openPicker() {
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
}

function chooseVariable() {
    fireEvent.mouseEnter(screen.getByText('Start'));
    fireEvent.click(screen.getByText('user_info'));
}

describe('workflow variable insertion', () => {
    it('appends to the editor when the caret is inside a variable badge', () => {
        const { editor, onChange } = renderEditor(`Before ${currentTime} after`);
        const badge = editor.querySelector('.textarea-badge')!;
        placeCaret(badge.firstChild!, 4);
        openPicker();
        placeCaret(badge.firstChild!, 4);
        chooseVariable();

        expect(onChange).toHaveBeenLastCalledWith(`Before ${currentTime} after${userInfo}`);
        expect(badge.textContent).toBe('Start/current_time');
    });

    it('inserts at the text caret even if opening the picker clears the selection', () => {
        const { editor, onChange } = renderEditor(`Before after ${currentTime}`);
        placeCaret(editor.firstChild!, 'Before '.length);
        openPicker();
        window.getSelection()!.removeAllRanges();
        chooseVariable();

        expect(onChange).toHaveBeenLastCalledWith(`Before ${userInfo}after ${currentTime}`);
    });

    it('appends without deleting content when no caret is available', () => {
        const { onChange } = renderEditor(`Before ${currentTime} after`);
        openPicker();
        chooseVariable();

        expect(onChange).toHaveBeenLastCalledWith(`Before ${currentTime} after${userInfo}`);
    });

    it('replaces the opening brace when the shortcut is used in plain text', async () => {
        const { editor, onChange } = renderEditor('Before {after');
        placeCaret(editor.firstChild!, 'Before {'.length);
        fireEvent.keyDown(editor, { key: '{' });
        await screen.findByText('Start');
        chooseVariable();

        expect(onChange).toHaveBeenLastCalledWith(`Before ${userInfo}after`);
    });
});
