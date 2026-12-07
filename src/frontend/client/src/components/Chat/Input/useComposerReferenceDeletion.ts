import { useLayoutEffect, type RefObject } from 'react';

const passiveKeys = new Set(['Shift', 'Control', 'Alt', 'Meta', 'Unidentified', 'Process']);

export function isPassiveReferenceKey(key: string) {
    return passiveKeys.has(key);
}

function isLineBoundary(node: Node) {
    return node instanceof Element && node.matches('br, div, p');
}

function previousInlineSibling(node: Node, root: HTMLElement): Node | null {
    for (let current: Node | null = node; current && current !== root && !isLineBoundary(current); current = current.parentNode) {
        if (current.previousSibling) return current.previousSibling;
    }
    return null;
}

function referenceBeforeCaret(root: HTMLElement, caret: Selection | null, selector: string): Element | null {
    const anchor = caret?.anchorNode;
    if (!anchor || !caret.isCollapsed || !root.contains(anchor)
        || (anchor.nodeType === Node.TEXT_NODE && caret.anchorOffset > 0)) return null;
    let previous: Node | null = anchor.childNodes[caret.anchorOffset - 1] ?? previousInlineSibling(anchor, root);
    // After joining blocks Chromium can leave the caret at the root boundary
    // immediately after the remaining paragraph rather than inside its end.
    if (anchor === root && previous instanceof Element && previous.matches('div, p')) previous = previous.lastChild;
    while (previous && !isLineBoundary(previous)) {
        if (previous instanceof Element && previous.matches(selector)) return previous;
        if (previous.nodeType === Node.TEXT_NODE && previous.textContent) break;
        previous = previous.lastChild ?? previousInlineSibling(previous, root);
    }
    return null;
}

function hasContentBeforeCaret(root: HTMLElement, caret: Selection, selector: string) {
    if (caret.anchorNode?.nodeType === Node.TEXT_NODE && caret.anchorOffset > 0) return true;
    const before = caret.getRangeAt(0).cloneRange();
    before.setStart(root, 0);
    const contents = before.cloneContents();
    return Boolean(contents.textContent || contents.querySelector(`br, ${selector}`));
}

function browserTargetsReference(event: InputEvent, reference: Element, selector: string) {
    const target = event.getTargetRanges?.()[0];
    if (!target || target.collapsed) return false;
    const range = reference.ownerDocument.createRange();
    range.setStart(target.startContainer, target.startOffset);
    range.setEnd(target.endContainer, target.endOffset);
    if (!range.intersectsNode(reference)) return false;
    const contents = range.cloneContents();
    return contents.querySelectorAll(selector).length === 1 && contents.textContent === reference.textContent;
}

export function useComposerReferenceDeletion(
    rootRef: RefObject<HTMLDivElement>, composing: RefObject<boolean>, disabled: boolean | undefined, selector: string,
) {
    useLayoutEffect(() => {
        const root = rootRef.current;
        if (!root || disabled) return;
        let selected: Element | null = null;
        const clear = () => {
            if (!selected) return;
            selected.removeAttribute('data-selected');
            root.removeAttribute('data-composer-chip-selected');
            selected = null;
        };
        const handleBeforeInput = (event: InputEvent) => {
            const caret = root.ownerDocument.getSelection();
            if (event.defaultPrevented || !event.cancelable || event.inputType !== 'deleteContentBackward'
                || composing.current || event.isComposing || !caret?.isCollapsed
                || !caret.anchorNode || !root.contains(caret.anchorNode)) {
                clear();
                return;
            }
            const reference = referenceBeforeCaret(root, caret, selector);
            const alreadySelected = selected === reference;
            clear();
            if (!reference) {
                // At the start, Chromium can remove a following non-editable
                // reference even though there is nothing to delete backwards.
                if (root.querySelector(selector) && !hasContentBeforeCaret(root, caret, selector)) event.preventDefault();
                return;
            }
            if (alreadySelected) {
                if (browserTargetsReference(event, reference, selector)) return;
                // A browser range can disagree with the caret. Delete the
                // highlighted reference through the native undo stack.
                event.preventDefault();
                const range = root.ownerDocument.createRange();
                range.selectNode(reference);
                const previous = caret.getRangeAt(0).cloneRange();
                caret.removeAllRanges();
                caret.addRange(range);
                if (!root.ownerDocument.execCommand('delete')) {
                    caret.removeAllRanges();
                    caret.addRange(previous);
                }
                return;
            }
            // Keep the native caret collapsed while the reference is highlighted.
            event.preventDefault();
            selected = reference;
            reference.setAttribute('data-selected', '');
            root.setAttribute('data-composer-chip-selected', '');
        };
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key !== 'Backspace' && !isPassiveReferenceKey(event.key)) clear();
        };
        const handleSelectionChange = () => {
            if (!selected) return;
            const caret = root.ownerDocument.getSelection();
            if (referenceBeforeCaret(root, caret, selector) !== selected) clear();
        };
        const listeners = new AbortController();
        const options = { signal: listeners.signal };
        root.addEventListener('beforeinput', handleBeforeInput, options);
        root.addEventListener('keydown', handleKeyDown, options);
        root.addEventListener('pointerdown', clear, options);
        root.addEventListener('blur', clear, options);
        root.addEventListener('compositionstart', clear, options);
        root.addEventListener('input', clear, options);
        root.ownerDocument.addEventListener('selectionchange', handleSelectionChange, options);
        return () => {
            listeners.abort();
            clear();
        };
    }, [rootRef, composing, disabled, selector]);
}
