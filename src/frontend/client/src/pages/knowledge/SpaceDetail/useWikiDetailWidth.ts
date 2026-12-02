import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from 'react';

/**
 * Width of the Wiki page detail column.
 *
 * The column sits on the right of a two-column grid, so dragging its left edge
 * to the left makes it wider: every pixel of movement is subtracted, not added.
 * The chosen width is a reading preference, not view state — it survives a
 * reload, and double-clicking the handle restores the default.
 */
export const MIN_DETAIL_WIDTH = 240;
export const MAX_DETAIL_WIDTH = 720;
export const DEFAULT_DETAIL_WIDTH = 258;
const STORAGE_KEY = 'wiki-detail-width';

const clamp = (value: number) => Math.max(MIN_DETAIL_WIDTH, Math.min(MAX_DETAIL_WIDTH, value));

function readStoredWidth(): number {
  try {
    const stored = parseInt(localStorage.getItem(STORAGE_KEY) || '', 10);
    return Number.isFinite(stored) && stored >= MIN_DETAIL_WIDTH && stored <= MAX_DETAIL_WIDTH
      ? stored
      : DEFAULT_DETAIL_WIDTH;
  } catch {
    return DEFAULT_DETAIL_WIDTH;
  }
}

function persist(width: number) {
  try {
    localStorage.setItem(STORAGE_KEY, String(width));
  } catch {
    /* Optional preference: a blocked storage must not break the panel. */
  }
}

export function useWikiDetailWidth() {
  const [width, setWidth] = useState<number>(readStoredWidth);
  const [isResizing, setIsResizing] = useState(false);
  const dragStart = useRef<{ startX: number; startWidth: number } | null>(null);
  const widthRef = useRef(width);
  widthRef.current = width;

  const startResizing = useCallback((event: ReactMouseEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    dragStart.current = { startX: event.clientX, startWidth: widthRef.current };
    setIsResizing(true);
  }, []);

  const reset = useCallback(() => {
    setWidth(DEFAULT_DETAIL_WIDTH);
    persist(DEFAULT_DETAIL_WIDTH);
  }, []);

  /** Keyboard resizing keeps the control usable without a pointer. */
  const nudge = useCallback((delta: number) => {
    setWidth(current => {
      const next = clamp(current - delta);
      persist(next);
      return next;
    });
  }, []);

  useEffect(() => {
    if (!isResizing) return;
    const onMove = (event: MouseEvent) => {
      const start = dragStart.current;
      if (!start) return;
      // Right-hand column: moving the pointer left widens the panel.
      setWidth(clamp(start.startWidth + (start.startX - event.clientX)));
    };
    const onUp = () => {
      setIsResizing(false);
      dragStart.current = null;
      persist(widthRef.current);
    };
    document.addEventListener('mousemove', onMove);
    document.addEventListener('mouseup', onUp);
    // Suppress text selection and force the resize cursor while dragging;
    // without this the pointer sweeps across text and highlights it.
    const previousCursor = document.body.style.cursor;
    const previousSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    return () => {
      document.removeEventListener('mousemove', onMove);
      document.removeEventListener('mouseup', onUp);
      document.body.style.cursor = previousCursor;
      document.body.style.userSelect = previousSelect;
    };
  }, [isResizing]);

  return { width, isResizing, startResizing, reset, nudge };
}
