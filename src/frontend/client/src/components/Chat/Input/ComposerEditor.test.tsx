jest.mock('react-dom/server', () => jest.requireActual('react-dom/server.node'));
import { fireEvent, render, screen } from '@testing-library/react';
import { Outlined } from 'bisheng-icons';
import { useRef, useState } from 'react';
import zh from '~/locales/zh-Hans/translation.json';
import { ComposerEditor, readComposerDocument, readSentComposerReferences, type ComposerEditorActions } from './ComposerEditor';
import { handleComposerResourceKeyDown } from './composerResourceKeyboard';
import { useComposerReferences } from './useComposerReferences';

function Harness({ disabled = false }) {
    const [text, setText] = useState('before after');
    const [skills, setSkills] = useState([{ name: 'ppt', display_name: 'PPT' }]);
    const { references, onReferencesChange } = useComposerReferences(skills, [], setSkills);
    return <>
        <ComposerEditor value={text} onChange={setText} references={references}
            onReferencesChange={onReferencesChange} onKeyDown={() => {}}
            placeholder="Write" disabled={disabled} />
        <output data-testid="text">{text}</output>
        <output data-testid="skills">{skills.map((item) => item.name).join(',')}</output>
        <button onClick={() => setSkills([...skills, { name: 'word', display_name: 'Word' }])}>add</button>
    </>;
}

function select(node: Node, start: number, end = start) {
    const range = document.createRange();
    range.setStart(node, start); range.setEnd(node, end);
    window.getSelection()?.removeAllRanges(); window.getSelection()?.addRange(range);
}

function backspace(editor: HTMLElement, target: Range) {
    const key = fireEvent.keyDown(editor, { key: 'Backspace' });
    if (!key) return false;
    const event = new InputEvent('beforeinput', {
        bubbles: true, cancelable: true, inputType: 'deleteContentBackward',
    });
    Object.defineProperty(event, 'getTargetRanges', { value: () => [target] });
    return fireEvent(editor, event);
}

test('references and editable text share the same DOM and line flow', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    expect(editor).toContainElement(screen.getByText('PPT'));
    expect(editor.textContent).toBe('PPTbefore after');
    expect(editor.querySelector('textarea')).toBeNull();
    expect(screen.getByTestId('text')).toHaveTextContent('before after');
});

test('a reference removed in the native document updates IDs, and undo restores its metadata', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    const token = screen.getByText('PPT').closest('[data-composer-reference]')!;
    token.remove(); fireEvent.input(editor);
    expect(screen.getByTestId('skills')).toBeEmptyDOMElement();
    editor.prepend(token); fireEvent.input(editor);
    expect(screen.getByTestId('skills')).toHaveTextContent('ppt');
    expect(screen.getByTestId('text')).toHaveTextContent('before after');
});

test('the first Backspace marks a reference with a collapsed caret, and the second allows native deletion', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    editor.focus();
    const token = screen.getByText('PPT').closest('[data-composer-reference]')!;
    const target = document.createRange();
    target.selectNode(token);
    select(editor, 1);

    expect(backspace(editor, target)).toBe(false);
    expect(token).toHaveAttribute('data-selected');
    expect(editor).toHaveAttribute('data-composer-chip-selected');
    const caret = window.getSelection();
    expect(caret?.isCollapsed).toBe(true);
    expect(caret?.anchorNode === editor).toBe(true);
    expect(caret?.anchorOffset).toBe(1);
    expect(screen.getByTestId('skills')).toHaveTextContent('ppt');

    expect(backspace(editor, target)).toBe(true);
    expect(token).not.toHaveAttribute('data-selected');
    expect(editor).not.toHaveAttribute('data-composer-chip-selected');
    // jsdom has no native contenteditable action. Apply the permitted edit and
    // its undo through the same input path as the browser.
    target.deleteContents();
    fireEvent.input(editor, { inputType: 'deleteContentBackward' });
    expect(screen.getByTestId('skills')).toBeEmptyDOMElement();
    editor.prepend(token);
    fireEvent.input(editor, { inputType: 'historyUndo' });
    expect(screen.getByTestId('skills')).toHaveTextContent('ppt');
});

test('moving the caret or beginning composition cancels a pending reference deletion', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    const token = screen.getByText('PPT').closest('[data-composer-reference]')!;
    const target = document.createRange();
    target.selectNode(token);
    select(editor, 1);
    expect(backspace(editor, target)).toBe(false);

    const text = editor.lastChild!;
    select(text, 1);
    fireEvent(document, new Event('selectionchange'));
    expect(token).not.toHaveAttribute('data-selected');
    const character = document.createRange();
    character.setStart(text, 0);
    character.setEnd(text, 1);
    expect(backspace(editor, character)).toBe(true);

    select(editor, 1);
    expect(backspace(editor, target)).toBe(false);
    fireEvent.compositionStart(editor);
    expect(token).not.toHaveAttribute('data-selected');
    expect(backspace(editor, target)).toBe(true);
});

test('the browser deletion range cannot select the following reference or delete it at the start', () => {
    render(<ComposerEditor value="" references={[
        { key: 'tool:calc', label: 'Calc', kind: 'tool' },
        { key: 'space:design', label: 'Design', kind: 'space' },
    ]} onChange={jest.fn()} onReferencesChange={jest.fn()} onKeyDown={jest.fn()} placeholder="Write" />);
    const editor = screen.getByRole('textbox');
    const left = screen.getByText('Calc').closest<HTMLElement>('[data-composer-reference]')!;
    const right = screen.getByText('Design').closest<HTMLElement>('[data-composer-reference]')!;
    const wrongTarget = document.createRange();
    wrongTarget.selectNode(right);
    const originalExecCommand = document.execCommand;
    const deleteSelection = jest.fn(() => {
        window.getSelection()?.getRangeAt(0).deleteContents();
        return true;
    });
    document.execCommand = deleteSelection;
    try {
        select(editor, 1);
        expect(backspace(editor, wrongTarget)).toBe(false);
        expect(left).toHaveAttribute('data-selected');
        expect(right).not.toHaveAttribute('data-selected');
        expect(backspace(editor, wrongTarget)).toBe(false);
        expect(deleteSelection).toHaveBeenCalledWith('delete');
        expect(editor).not.toContainElement(left);
        expect(editor).toContainElement(right);

        select(editor, 0);
        expect(backspace(editor, wrongTarget)).toBe(false);
        expect(deleteSelection).toHaveBeenCalledTimes(1);
        expect(right).not.toHaveAttribute('data-selected');
    } finally {
        document.execCommand = originalExecCommand;
    }
});

test('attachment Backspace handling yields to adjacent references and still handles the start of the editor', () => {
    const removeFile = jest.fn();
    render(<div onKeyDownCapture={event => handleComposerResourceKeyDown(event, false, false)}>
        <div data-composer-resource>
            <button data-composer-remove type="button" onClick={removeFile}>Remove file</button>
        </div>
        <Harness />
    </div>);
    const editor = screen.getByRole('textbox');
    const target = document.createRange();
    target.selectNode(screen.getByText('PPT').closest('[data-composer-reference]')!);
    select(editor, 1);
    expect(backspace(editor, target)).toBe(false);
    expect(removeFile).not.toHaveBeenCalled();
    expect(backspace(editor, target)).toBe(true);
    expect(removeFile).not.toHaveBeenCalled();

    select(editor, 0);
    expect(fireEvent.keyDown(editor, { key: 'Backspace' })).toBe(false);
    expect(removeFile).toHaveBeenCalledTimes(1);
});

test('select-all deletion clears both prompt and selected skills', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    editor.replaceChildren(); fireEvent.input(editor);
    expect(screen.getByTestId('text')).toBeEmptyDOMElement();
    expect(screen.getByTestId('skills')).toBeEmptyDOMElement();
    expect(editor).toHaveAttribute('data-empty', 'true');
});

test('menu insertion restores the caret in the middle of the sentence', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    select(editor.lastChild!, 7);
    fireEvent.blur(editor);
    const insert = jest.fn((_command, _show, markup) => {
        const range = window.getSelection()!.getRangeAt(0);
        range.insertNode(range.createContextualFragment(markup));
        return true;
    });
    document.execCommand = insert;
    fireEvent.click(screen.getByText('add'));
    expect(insert).toHaveBeenCalledWith('insertHTML', false, expect.stringContaining('skill:word'));
    window.getSelection()!.getRangeAt(0).insertNode(document.createTextNode('X'));
    expect(editor.textContent).toBe('PPTbefore WordXafter');
});

function RepeatedSelectionHarness() {
    const [skills, setSkills] = useState<{ name: string }[]>([]);
    const actions = useRef<ComposerEditorActions>(null);
    const binding = useComposerReferences(skills, [], setSkills);
    return <>
        <ComposerEditor value="" onChange={() => {}} {...binding} actionsRef={actions} onKeyDown={() => {}} placeholder="Write" />
        <button onClick={() => setSkills(previous => [...previous, { name: `skill-${previous.length}` }])}>select next</button>
        <button onClick={() => actions.current?.focusAtSelection()}>return to editor</button>
    </>;
}

test.each([false, true])('first selection in an empty editor restores the caret after the reference (previously focused: %s)', (focused) => {
    render(<RepeatedSelectionHarness />);
    const editor = screen.getByRole('textbox');
    const picker = screen.getByRole('button', { name: 'select next' });
    if (focused) {
        editor.focus();
        select(editor, 0);
    }
    picker.focus();
    const insert = jest.fn((_command, _show, markup = '') => {
        const range = window.getSelection()!.getRangeAt(0);
        range.insertNode(range.createContextualFragment(markup));
        // Chromium can leave the caret before a lone non-editable reference.
        select(editor, 0);
        return true;
    });
    document.execCommand = insert;
    fireEvent.click(picker);
    expect(insert).toHaveBeenCalledTimes(focused ? 1 : 0);

    picker.focus();
    select(editor, 0);
    fireEvent.click(screen.getByRole('button', { name: 'return to editor' }));
    expect(editor).toHaveFocus();
    const range = window.getSelection()!.getRangeAt(0);
    expect(range.collapsed).toBe(true);
    range.insertNode(document.createTextNode('X'));
    expect(editor.textContent).toBe('skill-0X');
});

test('consecutive menu insertions continue outside Chromium non-editable token caret positions', () => {
    render(<RepeatedSelectionHarness />);
    const editor = screen.getByRole('textbox');
    document.execCommand = jest.fn((_command, _show, markup = '') => {
        const range = window.getSelection()!.getRangeAt(0);
        const container = range.startContainer;
        const element = container instanceof Element ? container : container.parentElement;
        if (element?.closest('[contenteditable="false"]')) return false;
        const fragment = range.createContextualFragment(markup);
        const token = fragment.lastChild!;
        range.insertNode(fragment);
        // Match Chromium's native caret inside the inserted token's text.
        select(token.lastChild!.firstChild!, token.textContent!.length);
        return true;
    });
    const add = screen.getByRole('button', { name: 'select next' });
    fireEvent.click(add);
    fireEvent.click(add);
    fireEvent.click(add);
    // Undo and pointer restoration can also report a collapsed token caret.
    const lastToken = editor.querySelectorAll('[data-composer-reference]')[2];
    select(lastToken.lastChild!.firstChild!, lastToken.textContent!.length);
    fireEvent.blur(editor);
    fireEvent.click(add);
    expect(readComposerDocument(editor)).toEqual({ text: '', keys: ['skill:skill-0', 'skill:skill-1', 'skill:skill-2', 'skill:skill-3'] });
    expect(window.getSelection()!.anchorNode).toBe(editor);
    window.getSelection()!.getRangeAt(0).insertNode(document.createTextNode('X'));
    expect(editor.lastChild?.textContent).toBe('X');
});

test('IME publishes only the committed text and keeps the active document intact', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    fireEvent.compositionStart(editor);
    // eslint-disable-next-line no-restricted-syntax -- Chinese text is IME input data, not UI copy.
    const committedText = '中文';
    editor.lastChild!.textContent = committedText;
    fireEvent.input(editor);
    expect(screen.getByTestId('text')).toHaveTextContent('before after');
    fireEvent.compositionEnd(editor);
    expect(screen.getByTestId('text')).toHaveTextContent(committedText);
    expect(screen.getByTestId('skills')).toHaveTextContent('ppt');
});

test('paste inserts plain text instead of trusting pasted markup or reference IDs', () => {
    render(<Harness />);
    document.execCommand = jest.fn();
    fireEvent.paste(screen.getByRole('textbox'), {
        clipboardData: { getData: (type: string) => type === 'text/plain' ? '<hello>' : '<img onerror=alert(1)>' },
    });
    expect(document.execCommand).toHaveBeenCalledWith('insertText', false, '<hello>');
});

test('disabled editor exposes its read-only state', () => {
    render(<Harness disabled />);
    expect(screen.getByRole('textbox')).toHaveAttribute('contenteditable', 'false');
    expect(screen.getByRole('textbox')).toHaveAttribute('aria-disabled', 'true');
});

test('browser paragraph and trailing caret markers serialize to prompt newlines', () => {
    const editor = document.createElement('div');
    editor.innerHTML = 'first<div>second</div><div><br></div>';
    expect(readComposerDocument(editor).text).toBe('first\nsecond\n');
    editor.innerHTML = '<br>';
    expect(readComposerDocument(editor).text).toBe('');
});

test('a send snapshot keeps inline UTF-16 offsets after trimming and ignores unknown references', () => {
    const editor = document.createElement('div');
    editor.innerHTML = ' <span data-composer-reference="skill">stale DOM label</span> 😀<div><span data-composer-reference="tool"></span><span data-composer-reference="unknown"></span>next   <span data-composer-reference="space"></span></div>';
    const references = [
        { key: 'space', kind: 'space' as const, label: 'Articles' },
        { key: 'skill', kind: 'skill' as const, label: 'Report' },
        { key: 'tool', kind: 'tool' as const, label: 'Calculator' },
    ];
    expect(readComposerDocument(editor).text.trim()).toBe('😀\nnext');
    expect(readSentComposerReferences(editor, references)).toEqual([
        { kind: 'skill', label: 'Report', offset: 0 },
        { kind: 'tool', label: 'Calculator', offset: '😀\n'.length },
        { kind: 'space', label: 'Articles', offset: '😀\nnext'.length },
    ]);
});


test('empty focused editor keeps its hint until IME draft text arrives and restores it when cleared', () => {
    render(<Harness />);
    const editor = screen.getByRole('textbox');
    editor.replaceChildren();
    fireEvent.input(editor);
    fireEvent.focus(editor);
    expect(editor).toHaveAttribute('data-empty', 'true');

    fireEvent.compositionStart(editor);
    editor.textContent = "xin'dui'hua";
    fireEvent.input(editor);
    expect(editor).toHaveAttribute('data-empty', 'false');
    expect(screen.getByTestId('text')).toBeEmptyDOMElement();

    editor.textContent = zh.com_ui_new_chat;
    fireEvent.compositionEnd(editor);
    expect(screen.getByTestId('text')).toHaveTextContent(zh.com_ui_new_chat);
    expect(editor).toHaveAttribute('data-empty', 'false');

    editor.replaceChildren();
    fireEvent.input(editor);
    expect(editor).toHaveAttribute('data-empty', 'true');
    expect(screen.getByTestId('text')).toBeEmptyDOMElement();
});

function ToolHarness() {
    const [text, setText] = useState('Check inventory');
    const [tools, setTools] = useState([
        { id: 12, name: 'Inventory', children: [{ id: 41, tool_key: 'inventory' }] },
        { id: 13, name: 'Time', children: [{ id: 1, tool_key: 'get_current_time' }] },
    ]);
    const binding = useComposerReferences([], [], () => {}, undefined, tools, setTools);
    return <>
        <ComposerEditor value={text} onChange={setText} {...binding} onKeyDown={() => {}} placeholder="Write" />
        <output data-testid="tool-payload">{JSON.stringify(tools)}</output>
        <output data-testid="prompt">{text}</output>
        <button onClick={() => setTools(previous => previous.filter(tool => tool.id !== 12))}>uncheck inventory</button>
    </>;
}

test('inline tools preserve executable children while staying outside prompt text', () => {
    render(<ToolHarness />);
    const editor = screen.getByRole('textbox');
    expect(editor).toContainElement(screen.getByText('Inventory'));
    expect(readComposerDocument(editor)).toEqual({ text: 'Check inventory', keys: ['tool:12', 'tool:13'] });
    const inventory = screen.getByText('Inventory').closest('[data-composer-reference]')!;
    inventory.remove(); fireEvent.input(editor);
    expect(JSON.parse(screen.getByTestId('tool-payload').textContent!)).toEqual([
        { id: 13, name: 'Time', children: [{ id: 1, tool_key: 'get_current_time' }] },
    ]);
    editor.prepend(inventory); fireEvent.input(editor);
    expect(JSON.parse(screen.getByTestId('tool-payload').textContent!)[0].children).toEqual([{ id: 41, tool_key: 'inventory' }]);
    expect(screen.getByTestId('prompt')).toHaveTextContent('Check inventory');
});

test('unchecking tools and clearing the document update both reference and selection state', () => {
    render(<ToolHarness />);
    fireEvent.click(screen.getByRole('button', { name: 'uncheck inventory' }));
    expect(screen.queryByText('Inventory')).toBeNull();
    expect(screen.getByText('Time')).toBeInTheDocument();
    const editor = screen.getByRole('textbox');
    editor.replaceChildren(); fireEvent.input(editor);
    expect(screen.getByTestId('tool-payload')).toHaveTextContent('[]');
    expect(screen.getByTestId('prompt')).toBeEmptyDOMElement();
});


test('resource icons, names and click selection form one atomic reference', () => {
    const references = [
        { key: 'skill:report', kind: 'skill' as const, label: 'Report' },
        { key: 'tool:7', kind: 'tool' as const, label: 'Time' },
        { key: 'space:space:7', kind: 'space' as const, label: '<img src=x onerror=alert(1)>' },
    ];
    render(<ComposerEditor value="Draft" references={references} placeholder="Write"
        onChange={() => {}} onReferencesChange={() => {}} onKeyDown={() => {}} />);
    const editor = screen.getByRole('textbox');
    const tokens = editor.querySelectorAll('[data-composer-reference]');
    tokens.forEach((token, index) => {
        expect(token).toHaveAttribute('contenteditable', 'false');
        expect(token).toHaveAttribute('data-reference-kind', references[index].kind);
        expect(token.textContent).toBe(references[index].label);
        const icon = token.querySelector('svg')!;
        expect(icon).toHaveAttribute('aria-hidden', 'true');
        fireEvent.click(icon.querySelector('path')!);
        const range = window.getSelection()!.getRangeAt(0);
        expect(range.cloneContents().firstChild).toEqual(token);
    });
    expect(editor.querySelector('img')).toBeNull();
    expect(readComposerDocument(editor)).toEqual({ text: 'Draft', keys: references.map(ref => ref.key) });
});

function TaggedSpaceHarness() {
    const [text, setText] = useState('Question');
    const [spaces, setSpaces] = useState([{ id: '12', name: '#Space', type: 'space', tag: { id: 7, name: 'Report' } }]);
    const binding = useComposerReferences([], spaces, () => {}, setSpaces);
    return <>
        <ComposerEditor value={text} onChange={setText} {...binding} onKeyDown={() => {}} placeholder="Write" />
        <output data-testid="spaces">{JSON.stringify(spaces)}</output>
    </>;
}

test('deleting and restoring the tag DOM token preserves its space and tag metadata', () => {
    render(<><TaggedSpaceHarness /><Outlined.Book data-testid="navigation-book" /></>);
    const editor = screen.getByRole('textbox');
    const token = screen.getByText('#Report').closest('[data-composer-reference]')!;
    expect(token).toHaveAttribute('data-reference-kind', 'tag');
    expect(token).toHaveClass('dsh-inline-reference');
    expect(token.querySelector('svg')).toBeNull();
    const space = screen.getByText('#Space').closest('[data-composer-reference]')!;
    expect(space).toHaveAttribute('data-reference-kind', 'space');
    expect(space.querySelector('svg')?.innerHTML).toBe(screen.getByTestId('navigation-book').innerHTML);
    token.remove(); fireEvent.input(editor);
    expect(JSON.parse(screen.getByTestId('spaces').textContent!)).toEqual([{ id: '12', name: '#Space', type: 'space' }]);
    editor.prepend(token); fireEvent.input(editor);
    expect(JSON.parse(screen.getByTestId('spaces').textContent!)[0].tag).toEqual({ id: 7, name: 'Report' });
    expect(readComposerDocument(editor).text).toBe('Question');
});

test('cached tool names use display labels without changing execution metadata', () => {
    const cached = [{ id: 4, name: 'Dalle3 drawing', children: [{ id: 4, tool_key: 'dalle_image_generator' }] }];
    const update = jest.fn();
    function CachedToolHarness() {
        const binding = useComposerReferences([], [], () => {}, undefined, cached, update, () => 'Image generation');
        return <ComposerEditor value="Draw a cat" onChange={() => {}} {...binding} onKeyDown={() => {}} placeholder="Write" />;
    }
    render(<CachedToolHarness />);
    const editor = screen.getByRole('textbox');
    expect(editor).toContainElement(screen.getByText('Image generation'));
    expect(screen.queryByText('Dalle3 drawing')).toBeNull();
    expect(readComposerDocument(editor)).toEqual({ text: 'Draw a cat', keys: ['tool:4'] });
    expect(cached[0].children[0].tool_key).toBe('dalle_image_generator');
    expect(update).not.toHaveBeenCalled();
});

test('reference label changes update existing tokens without replacing them or prompt text', () => {
    const props = { value: 'Draw a cat', onChange: jest.fn(), onReferencesChange: jest.fn(), onKeyDown: () => {}, placeholder: 'Write' };
    const { rerender } = render(<ComposerEditor {...props} references={[{ key: 'tool:4', kind: 'tool', label: 'Dalle3 drawing' }]} />);
    const token = screen.getByText('Dalle3 drawing').closest('[data-composer-reference]');
    rerender(<ComposerEditor {...props} references={[{ key: 'tool:4', kind: 'tool', label: 'Image generation' }]} />);
    expect(screen.getByText('Image generation').closest('[data-composer-reference]')).toBe(token);
    expect(token).toHaveAttribute('title', 'Image generation');
    expect(readComposerDocument(screen.getByRole('textbox'))).toEqual({ text: 'Draw a cat', keys: ['tool:4'] });
    expect(props.onChange).not.toHaveBeenCalled();
    expect(props.onReferencesChange).not.toHaveBeenCalled();
});
