import { forwardRef, useCallback, useImperativeHandle, useLayoutEffect, useRef } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { Outlined } from 'bisheng-icons';
import type { ClipboardEvent, CompositionEvent, KeyboardEvent, Ref, UIEvent } from 'react';
import { useComposerReferenceDeletion } from './useComposerReferenceDeletion';
import '../inline-chat-reference.css';

export interface ComposerReference {
    key: string;
    kind: 'skill' | 'tool' | 'space' | 'org' | 'tag';
    label: string;
}

export interface ComposerEditorActions {
    focusAtSelection: () => void;
}

interface ComposerEditorProps {
    value: string;
    references: ComposerReference[];
    actionsRef?: Ref<ComposerEditorActions>;
    disabled?: boolean;
    placeholder: string;
    className?: string;
    onChange: (value: string) => void;
    onReferencesChange: (keys: string[]) => void;
    onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void;
    onPaste?: (event: ClipboardEvent<HTMLDivElement>) => void;
    onScroll?: (event: UIEvent<HTMLDivElement>) => void;
    onCompositionStart?: (event: CompositionEvent<HTMLDivElement>) => void;
    onCompositionEnd?: (event: CompositionEvent<HTMLDivElement>) => void;
}

const tokenSelector = '[data-composer-reference]';

function applySelection(range: Range) {
    const selection = window.getSelection();
    selection?.removeAllRanges();
    selection?.addRange(range);
}

/** Read the editable document while keeping reference identity separate from prompt text. */
export function readComposerDocument(root: HTMLElement) {
    const keys: string[] = [];
    const visit = (node: Node): string => {
        if (node.nodeType === Node.TEXT_NODE) return node.textContent || '';
        if (!(node instanceof HTMLElement)) return '';
        const key = node.dataset.composerReference;
        if (key) { keys.push(key); return ''; }
        if (node.tagName === 'BR') return node.nextSibling ? '\n' : '';
        const content = Array.from(node.childNodes).map(visit).join('');
        return /^(DIV|P)$/.test(node.tagName) && node !== root && node.previousSibling
            ? `\n${content}` : content;
    };
    return { text: visit(root), keys };
}

const referenceIcons = {
    skill: Outlined.Skill,
    tool: Outlined.Hammer,
    space: Outlined.Book,
    org: Outlined.FolderClose,
    tag: null,
};
const iconMarkup = new Map<ComposerReference['kind'], string>();

function createReference(reference: ComposerReference) {
    const token = document.createElement('span');
    token.dataset.composerReference = reference.key;
    token.setAttribute('contenteditable', 'false');
    token.className = 'dsh-inline-reference';
    token.dataset.referenceKind = reference.kind;
    token.title = reference.label;
    // Only trusted icon components produce markup; resource names stay text nodes.
    if (!iconMarkup.has(reference.kind)) {
        const Icon = referenceIcons[reference.kind];
        iconMarkup.set(reference.kind, Icon ? renderToStaticMarkup(<Icon size={14} aria-hidden="true" focusable="false" />) : '');
    }
    token.innerHTML = iconMarkup.get(reference.kind)!;
    const label = document.createElement('span');
    label.className = 'dsh-inline-reference-label';
    label.textContent = reference.label;
    token.append(label);
    return token;
}

/** One native editing surface owns text, references, selection and the undo stack. */
export const ComposerEditor = forwardRef<HTMLDivElement, ComposerEditorProps>(function ComposerEditor({
    value, references, actionsRef, disabled, placeholder, className, onChange, onReferencesChange,
    onKeyDown, onPaste, onScroll, onCompositionStart, onCompositionEnd,
}, forwardedRef) {
    const rootRef = useRef<HTMLDivElement>(null);
    const bookmark = useRef<Range | null>(null);
    const composing = useRef(false);
    useComposerReferenceDeletion(rootRef, composing, disabled, tokenSelector);
    const callbacks = useRef({ onChange, onReferencesChange });
    callbacks.current = { onChange, onReferencesChange };
    useImperativeHandle(forwardedRef, () => rootRef.current!, []);

    const saveSelection = () => {
        const selection = window.getSelection();
        if (selection?.rangeCount && rootRef.current?.contains(selection.anchorNode)) {
            const range = selection.getRangeAt(0).cloneRange();
            const container = range.startContainer;
            const element = container instanceof HTMLElement ? container : container.parentElement;
            const token = element?.closest(tokenSelector);
            // Chromium may leave a collapsed caret inside a non-editable token
            // after insertion or undo. Continue at its editable sibling boundary.
            if (range.collapsed && token) {
                range.setStartAfter(token); range.collapse(true);
                applySelection(range);
            }
            bookmark.current = range;
        }
    };
    const publish = () => {
        const root = rootRef.current;
        if (!root) return;
        const result = readComposerDocument(root);
        callbacks.current.onChange(result.text);
        callbacks.current.onReferencesChange([...new Set(result.keys)]);
        root.dataset.empty = String(!result.text && !result.keys.length);
        saveSelection();
    };
    const focusAtSelection = useCallback(() => {
        const root = rootRef.current;
        if (!root || disabled) return;
        const saved = bookmark.current;
        root.focus({ preventScroll: true });
        if (!saved) return;
        const range = root.contains(saved.startContainer) && root.contains(saved.endContainer)
            ? saved : document.createRange();
        if (range !== saved) { range.selectNodeContents(root); range.collapse(false); }
        applySelection(range);
    }, [disabled]);
    useImperativeHandle(actionsRef, () => ({ focusAtSelection }), [focusAtSelection]);

    const rememberAfterReference = (token: Node) => {
        const range = document.createRange();
        range.setStartAfter(token);
        range.collapse(true);
        bookmark.current = range;
        return range;
    };

    useLayoutEffect(() => {
        const root = rootRef.current;
        if (!root || composing.current) return;
        const current = readComposerDocument(root);
        // External prompt replacement (send, preset, voice) is explicit. Normal
        // typing already matches value, so React leaves the live DOM and caret alone.
        if (current.text !== value) {
            const retained = Array.from(root.querySelectorAll<HTMLElement>(tokenSelector));
            root.replaceChildren(...retained, document.createTextNode(value));
            bookmark.current = null;
        }
        const wanted = new Set(references.map((reference) => reference.key));
        const byKey = new Map(references.map((reference) => [reference.key, reference]));
        for (const token of root.querySelectorAll<HTMLElement>(tokenSelector)) {
            if (!wanted.has(token.dataset.composerReference!)) token.remove();
            else {
                const reference = byKey.get(token.dataset.composerReference!)!;
                const label = token.querySelector('.dsh-inline-reference-label');
                if (label && label.textContent !== reference.label) label.textContent = reference.label;
                token.title = reference.label;
            }
        }
        const present = new Set(readComposerDocument(root).keys);
        const added = references.filter((reference) => !present.has(reference.key));
        if (added.length) {
            if (bookmark.current && !disabled) {
                focusAtSelection();
                // Native insertion participates in the browser's selection/undo
                // transaction. Markup is constructed from escaped DOM text only.
                const inserted = document.execCommand('insertHTML', false, added.map((reference) => createReference(reference).outerHTML).join(''));
                const lastKey = added.at(-1)?.key;
                const last = inserted && Array.from(root.querySelectorAll<HTMLElement>(tokenSelector))
                    .find((token) => token.dataset.composerReference === lastKey);
                // Chromium can report the start of an otherwise empty editor
                // after inserting a non-editable reference.
                if (last) applySelection(rememberAfterReference(last));
                else saveSelection();
            } else {
                const fragment = document.createDocumentFragment();
                added.forEach((reference) => fragment.append(createReference(reference)));
                const last = fragment.lastChild!;
                root.prepend(fragment);
                rememberAfterReference(last);
            }
        }
        root.dataset.empty = String(!readComposerDocument(root).text && !references.length);
    }, [value, references, disabled, focusAtSelection]);

    return <div
        ref={rootRef}
        role="textbox"
        aria-multiline="true"
        aria-label={placeholder}
        aria-disabled={disabled}
        data-placeholder={placeholder}
        data-testid="ai-chat-input"
        contentEditable={!disabled}
        suppressContentEditableWarning
        className={`dsh-composer-editor ${className || ''}`}
        onInput={() => {
            if (composing.current) {
                // IME draft text controls placeholder visibility before it is committed.
                const root = rootRef.current;
                if (root) {
                    const draft = readComposerDocument(root);
                    root.dataset.empty = String(!draft.text && !draft.keys.length);
                }
            } else {
                publish();
            }
        }}
        onBlur={saveSelection}
        onKeyUp={saveSelection}
        onMouseUp={saveSelection}
        onClick={(event) => {
            const target = event.target as HTMLElement;
            const token = target.closest(tokenSelector);
            if (disabled || !token) return;
            const range = document.createRange();
            range.selectNode(token);
            applySelection(range);
            saveSelection();
        }}
        onKeyDown={onKeyDown}
        onScroll={onScroll}
        onCompositionStart={(event) => { composing.current = true; onCompositionStart?.(event); }}
        onCompositionEnd={(event) => {
            composing.current = false;
            publish();
            onCompositionEnd?.(event);
        }}
        onPaste={(event) => {
            onPaste?.(event);
            if (event.defaultPrevented || disabled) return;
            event.preventDefault();
            // Pasted HTML never supplies reference IDs or executable markup.
            document.execCommand('insertText', false, event.clipboardData.getData('text/plain'));
        }}
    />;
});
