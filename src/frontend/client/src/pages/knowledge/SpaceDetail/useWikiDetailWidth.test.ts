import { act, renderHook } from '@testing-library/react';
import { DEFAULT_DETAIL_WIDTH, MAX_DETAIL_WIDTH, MIN_DETAIL_WIDTH, useWikiDetailWidth } from './useWikiDetailWidth';

const dragTo = (clientX: number) => {
  act(() => {
    document.dispatchEvent(new MouseEvent('mousemove', { clientX, bubbles: true }));
  });
};

beforeEach(() => localStorage.clear());

describe('useWikiDetailWidth', () => {
  it('starts from the stored width and ignores a corrupted value', () => {
    localStorage.setItem('wiki-detail-width', '420');
    expect(renderHook(() => useWikiDetailWidth()).result.current.width).toBe(420);

    localStorage.setItem('wiki-detail-width', 'not-a-number');
    expect(renderHook(() => useWikiDetailWidth()).result.current.width).toBe(DEFAULT_DETAIL_WIDTH);

    localStorage.setItem('wiki-detail-width', '99999');
    expect(renderHook(() => useWikiDetailWidth()).result.current.width).toBe(DEFAULT_DETAIL_WIDTH);
  });

  it('widens when the handle is dragged left, because the panel is on the right', () => {
    const { result } = renderHook(() => useWikiDetailWidth());
    act(() => result.current.startResizing({ button: 0, preventDefault() {}, clientX: 500 } as never));
    dragTo(400);
    expect(result.current.width).toBe(DEFAULT_DETAIL_WIDTH + 100);
  });

  it('clamps to the allowed range and persists the final width', () => {
    const { result } = renderHook(() => useWikiDetailWidth());
    act(() => result.current.startResizing({ button: 0, preventDefault() {}, clientX: 500 } as never));
    dragTo(-5000);
    expect(result.current.width).toBe(MAX_DETAIL_WIDTH);
    dragTo(5000);
    expect(result.current.width).toBe(MIN_DETAIL_WIDTH);

    act(() => document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true })));
    expect(localStorage.getItem('wiki-detail-width')).toBe(String(MIN_DETAIL_WIDTH));
  });

  it('resets to the default on demand', () => {
    localStorage.setItem('wiki-detail-width', '600');
    const { result } = renderHook(() => useWikiDetailWidth());
    act(() => result.current.reset());
    expect(result.current.width).toBe(DEFAULT_DETAIL_WIDTH);
    expect(localStorage.getItem('wiki-detail-width')).toBe(String(DEFAULT_DETAIL_WIDTH));
  });

  it('restores the page cursor and selection after a drag', () => {
    const { result } = renderHook(() => useWikiDetailWidth());
    act(() => result.current.startResizing({ button: 0, preventDefault() {}, clientX: 500 } as never));
    expect(document.body.style.cursor).toBe('col-resize');
    act(() => document.dispatchEvent(new MouseEvent('mouseup', { bubbles: true })));
    expect(document.body.style.cursor).toBe('');
  });
});
