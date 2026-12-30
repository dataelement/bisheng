import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { locateConversation, type HistoryWindow } from '~/api/conversationSearch';
import { useAuthContext, useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { highlight } from './highlight';

interface SearchHistoryProps {
  chatId?: string | null;
}
type Hit = { scope: string; chat: string; keyword: string; target: string };
type Direction = 'around' | 'older' | 'newer';

function highlightContext(text: string, keyword: string, active: boolean) {
  const folded = text.toLocaleLowerCase();
  const needle = keyword.toLocaleLowerCase();
  if (!needle) return text;
  const ranges: Array<[number, number]> = [];
  let cursor = 0;
  while (cursor < folded.length) {
    const start = folded.indexOf(needle, cursor);
    if (start < 0) break;
    ranges.push([Math.max(0, start - 20), Math.min(text.length, start + needle.length + 20)]);
    cursor = start + Math.max(needle.length, 1);
  }
  if (!ranges.length) return text;
  const merged = ranges.reduce<Array<[number, number]>>((result, [start, end]) => {
    const previous = result.at(-1);
    if (previous && start <= previous[1]) previous[1] = Math.max(previous[1], end);
    else result.push([start, end]);
    return result;
  }, []);
  const pieces: ReactNode[] = [];
  let offset = 0;
  merged.forEach(([start, end], index) => {
    if (start > offset) pieces.push(text.slice(offset, start));
    pieces.push(<span key={`${start}-${index}`} className={active ? 'rounded bg-blue-500/[0.10]' : ''}>{highlight(text.slice(start, end), keyword, true, active)}</span>);
    offset = end;
  });
  if (offset < text.length) pieces.push(text.slice(offset));
  return pieces;
}

export function SearchHistory({ chatId }: SearchHistoryProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const { user } = useAuthContext();
  const hit = location.state?.searchHit as Hit | undefined;
  if (!hit || hit.chat !== chatId || hit.scope !== JSON.stringify([user?.tenant_id, user?.id])) return null;
  const exit = () =>
    navigate(location.pathname + location.search, {
      replace: true,
      state: { ...location.state, searchHit: undefined },
    });
  return <WindowView key={location.key} hit={hit} onExit={exit} />;
}

// Historical pages have their own scroller. The active renderer keeps its
// stream, composer, and follow state without receiving any historical rows.
function WindowView({ hit, onExit }: { hit: Hit; onExit: () => void }) {
  const localize = useLocalize();
  const [page, setPage] = useState<HistoryWindow>();
  const [failed, setFailed] = useState<Direction>();
  const [missing, setMissing] = useState(false);
  const [flash, setFlash] = useState(true);
  const section = useRef<HTMLDivElement>(null);
  const selected = useRef<HTMLDivElement>(null);
  const active = useRef<AbortController>();
  const anchor = useRef<{ height: number; top: number }>();
  const positioned = useRef(false);
  const timer = useRef<number>();
  const returnToLatest = () => {
    const live =
      section.current?.parentElement?.parentElement?.querySelector<HTMLElement>('[data-live-history]');
    if (live) live.scrollTop = live.scrollHeight;
    onExit();
  };
  const exitRef = useRef(onExit);
  exitRef.current = onExit;

  const load = useCallback(
    async (direction: Direction, current?: HistoryWindow) => {
      const id = direction === 'around' ? hit.target : current?.[direction];
      if (!id || active.current) return;
      const controller = new AbortController();
      active.current = controller;
      setFailed(undefined);
      try {
        const result = await locateConversation(hit.chat, id, direction, controller.signal);
        if (controller.signal.aborted) return;
        if (
          !result ||
          (direction === 'around' &&
            !result.items.some(
              (item) => item.id === id && item.text.toLowerCase().includes(hit.keyword.toLowerCase()),
            ))
        ) {
          setMissing(true);
          return;
        }
        if (!current || direction === 'around') {
          setPage(result);
          return;
        }
        const node = section.current;
        if (direction === 'older' && node)
          anchor.current = { height: node.scrollHeight, top: node.scrollTop };
        const known = new Set(current.items.map((item) => item.id));
        const fresh = result.items.filter((item) => !known.has(item.id));
        setPage({
          ...current,
          [direction]: result[direction],
          items: direction === 'older' ? [...fresh, ...current.items] : [...current.items, ...fresh],
        });
      } catch {
        if (!controller.signal.aborted) setFailed(direction);
      } finally {
        if (active.current === controller) active.current = undefined;
      }
    },
    [hit.chat, hit.keyword, hit.target],
  );

  useEffect(() => {
    void load('around');
    const sent = (event: Event) => {
      if ((event as CustomEvent).detail === hit.chat) exitRef.current();
    };
    window.addEventListener('workbench:message-sent', sent);
    return () => {
      window.removeEventListener('workbench:message-sent', sent);
      active.current?.abort();
      active.current = undefined;
      window.clearTimeout(timer.current);
    };
  }, [hit.chat, load]);

  useLayoutEffect(() => {
    const node = section.current;
    if (!node || !page) return;
    if (anchor.current) {
      node.scrollTop = anchor.current.top + node.scrollHeight - anchor.current.height;
      anchor.current = undefined;
    } else if (!positioned.current && selected.current) {
      const el = selected.current;
      const focus = el.offsetHeight > node.clientHeight ? (el.querySelector('[data-search-match]') ?? el) : el;
      node.scrollTop +=
        focus.getBoundingClientRect().top -
        node.getBoundingClientRect().top -
        (node.clientHeight - focus.clientHeight) / 2;
      positioned.current = true;
      timer.current = window.setTimeout(() => setFlash(false), 2500);
    }
  }, [page]);

  return (
    <div className="absolute inset-0 z-30 bg-white text-text-1">
      <div
        ref={section}
        className="h-full overflow-y-auto overscroll-contain [overflow-anchor:none]"
        onScroll={(e) => {
          if (!page || failed || missing || !positioned.current) return;
          const node = e.currentTarget;
          if (node.scrollTop < 60 && page.older) void load('older', page);
          else if (node.scrollHeight - node.scrollTop - node.clientHeight < 60 && page.newer)
            void load('newer', page);
        }}
        onWheel={(e) => {
          if (!page || active.current || failed || missing) return;
          const node = e.currentTarget;
          if (e.deltaY < 0 && node.scrollTop <= 1) void load('older', page);
          if (e.deltaY > 0 && node.scrollHeight - node.scrollTop - node.clientHeight <= 1) {
            if (page.newer) void load('newer', page);
            else returnToLatest();
          }
        }}
      >
        <div className="mx-auto flex max-w-[800px] flex-col gap-6 px-5 pb-40 pt-6">
          {missing ? (
            <p role="status">{localize('conversationSearch.missing')}</p>
          ) : !page && !failed ? (
            <p>{localize('conversationSearch.loading')}</p>
          ) : (
            page?.items.map((item) => {
              const target = item.id === hit.target;
              return (
                <div
                  key={item.id}
                  ref={target ? selected : undefined}
                  className={cn(
                    'whitespace-pre-wrap break-words rounded-xl px-3 py-2 text-body leading-6 transition-colors',
                    item.question && !target && 'max-w-[85%] self-end bg-fill-2',
                  )}
                >
                  {target ? highlightContext(item.text, hit.keyword, flash) : item.text}
                </div>
              );
            })
          )}
        </div>
      </div>
      <div className="absolute inset-x-0 bottom-4 flex justify-center gap-2">
        {failed && (
          <button className="rounded-full border bg-white px-4 py-2" onClick={() => void load(failed, page)}>
            {localize('conversationSearch.loadError')}
          </button>
        )}
        <button
          className="rounded-full border border-border-base bg-white px-4 py-2 text-caption shadow-sm"
          onClick={returnToLatest}
        >
          {localize('conversationSearch.latest')}
        </button>
      </div>
    </div>
  );
}
