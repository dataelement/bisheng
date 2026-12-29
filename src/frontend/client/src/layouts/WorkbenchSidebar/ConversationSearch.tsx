import { Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useEffect, useRef, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { searchConversations, type ConversationHit } from '~/api/conversationSearch';
import { ConversationHistoryDate } from '~/components/Conversations/ConversationHistoryDate';
import { highlight } from '~/components/Conversations/highlight';
import { Dialog, DialogContent, DialogTitle } from '~/components/ui/Dialog';
import { useAuthContext, useLocalize } from '~/hooks';
import { cn } from '~/utils';

interface Props {
  onNavigate: () => void;
}

export function ConversationSearch({ onNavigate }: Props) {
  const [open, setOpen] = useState(false);
  const localize = useLocalize();
  const label = localize('conversationSearch.label');
  const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? '⌘K' : 'Ctrl+K';
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (
        e.isComposing ||
        e.defaultPrevented ||
        e.altKey ||
        e.shiftKey ||
        !(e.metaKey || e.ctrlKey) ||
        e.key.toLowerCase() !== 'k'
      )
        return;
      e.preventDefault();
      setOpen(true);
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, []);
  return (
    <>
      <Tooltip content={label + '　' + shortcut}>
        <button
          type="button"
          ref={trigger}
          aria-label={label}
          className="flex size-[30px] shrink-0 items-center justify-center rounded-lg text-text-2 hover:bg-fill-1 hover:text-text-1"
          onClick={() => setOpen(true)}
        >
          <Outlined.Search className="size-4" />
        </button>
      </Tooltip>
      <Dialog open={open} onOpenChange={setOpen}>
        {open && (
          <SearchPanel
            onClose={() => {
              setOpen(false);
              trigger.current?.focus();
            }}
            onNavigate={() => {
              setOpen(false);
              onNavigate();
            }}
          />
        )}
      </Dialog>
    </>
  );
}

function SearchPanel({ onClose, onNavigate }: Props & { onClose: () => void }) {
  const localize = useLocalize();
  const navigate = useNavigate();
  const { user } = useAuthContext();
  const scope = JSON.stringify([user?.tenant_id, user?.id]);
  const [raw, setRaw] = useState('');
  const [keyword, setKeyword] = useState('');
  const [composing, setComposing] = useState(false);
  const [active, setActive] = useState(-1);
  const [keyboardActive, setKeyboardActive] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const touchStartY = useRef<number | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const waiting = composing || raw.trim() !== keyword;
  useEffect(() => {
    if (composing) return;
    const timer = setTimeout(
      () => {
        setKeyword(raw.trim());
        setActive(-1);
        setKeyboardActive(false);
        if (list.current) list.current.scrollTop = 0;
      },
      raw.trim() ? 300 : 0,
    );
    return () => clearTimeout(timer);
  }, [raw, composing]);
  const query = useInfiniteQuery({
    queryKey: ['personal-chat-search', scope, keyword],
    queryFn: ({ pageParam = 0, signal }) => searchConversations(keyword, pageParam, signal),
    getNextPageParam: (page, pages) => {
      // Stop if an older backend repeats the first page for an empty keyword.
      const offset = pages[pages.length - 2]?.next ?? 0;
      return page.next != null && page.next > offset ? page.next : undefined;
    },
    refetchInterval: (data) => (keyword && data?.pages[0]?.indexing ? 1500 : false),
    cacheTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
  const first = query.data?.pages[0];
  const hits = waiting
    ? []
    : Array.from(
        new Map(
          query.data?.pages.flatMap((page) => page.items.map((hit) => [hit.chat_id, hit] as const)),
        ).values(),
      );
  const load = () => {
    if (query.hasNextPage && !query.isFetching && !query.isError && !waiting) {
      void query.fetchNextPage({ cancelRefetch: false });
    }
  };
  // When all ten recent rows fit, a downward gesture won't fire a native scroll event.
  const loadIfListFits = (node: HTMLDivElement) => {
    if (node.scrollHeight <= node.clientHeight) load();
  };
  const open = (hit?: ConversationHit) => {
    if (!hit) return;
    const id = encodeURIComponent(hit.chat_id);
    const path =
      hit.flow_type === 20
        ? '/linsight/' + id
        : hit.flow_type === 15
          ? '/c/' + id
          : '/app/' + id + '/' + encodeURIComponent(hit.flow_id) + '/' + hit.flow_type;
    onNavigate();
    navigate(path, {
      state: hit.target ? { searchHit: { scope, chat: hit.chat_id, target: hit.target, keyword } } : null,
    });
  };
  const selected = active >= 0 ? Math.min(active, hits.length - 1) : -1;
  const showEmptyState = !waiting && query.isSuccess && !first?.indexing && !hits.length;
  const keyClass =
    'inline-flex h-5 min-w-6 items-center justify-center rounded border border-border-base px-1 font-sans text-caption text-text-2';
  return (
    <DialogContent
      close={false}
      aria-describedby={undefined}
      overlayClassName="bg-black/30"
      className="flex h-[600px] max-h-[calc(100vh-64px)] w-[min(720px,calc(100vw-32px))] max-w-none flex-col gap-0 overflow-hidden rounded-[14px] border-0 bg-white p-0 text-text-1 shadow-xl sm:rounded-[14px]"
      onOpenAutoFocus={(e) => {
        e.preventDefault();
        input.current?.focus();
      }}
      onEscapeKeyDown={(e) => {
        if (composing) e.preventDefault();
      }}
    >
      <DialogTitle className="sr-only">{localize('conversationSearch.label')}</DialogTitle>
      <div className="flex h-14 shrink-0 items-center gap-3 border-b border-border-base px-[18px] text-text-3">
        <Outlined.Search className="size-4 shrink-0" />
        <input
          ref={input}
          value={raw}
          type="text"
          maxLength={100}
          role="combobox"
          autoComplete="off"
          aria-label={localize('conversationSearch.label')}
          aria-expanded
          aria-controls="conversation-results"
          aria-activedescendant={selected >= 0 ? 'hit-' + selected : undefined}
          className="min-w-0 flex-1 border-none bg-transparent text-base text-text-1 caret-blue-500 outline-none placeholder:text-text-3"
          placeholder={localize('conversationSearch.placeholder')}
          onChange={(e) => setRaw(e.target.value)}
          onCompositionStart={() => setComposing(true)}
          onCompositionEnd={(e) => {
            setRaw(e.currentTarget.value);
            setComposing(false);
          }}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing || waiting) return;
            if (e.key === 'Enter') {
              e.preventDefault();
              open(hits[selected >= 0 ? selected : 0]);
            }
            if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
            e.preventDefault();
            const next = Math.max(0, Math.min(hits.length - 1, selected + (e.key === 'ArrowUp' ? -1 : 1)));
            setActive(next);
            setKeyboardActive(true);
            list.current?.querySelector('#hit-' + next)?.scrollIntoView({ block: 'nearest' });
            if (e.key === 'ArrowDown' && next === hits.length - 1) load();
          }}
        />
        <button
          type="button"
          aria-label={localize('conversationSearch.close')}
          className="flex size-6 shrink-0 items-center justify-center rounded-md text-text-3 hover:bg-fill-1 hover:text-text-1"
          onClick={onClose}
        >
          <Outlined.Close className="size-4" />
        </button>
      </div>
      <div
        ref={list}
        className="relative min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-6 pt-4"
        onScroll={(e) => {
          const node = e.currentTarget;
          if (node.scrollTop > 0 && node.scrollHeight - node.scrollTop - node.clientHeight <= 1) load();
        }}
        onWheel={(e) => {
          if (e.deltaY > 0 && !e.ctrlKey) loadIfListFits(e.currentTarget);
        }}
        onTouchStart={(e) => {
          touchStartY.current = e.touches.length === 1 ? e.touches[0].clientY : null;
        }}
        onTouchEnd={(e) => {
          const start = touchStartY.current;
          touchStartY.current = null;
          if (start !== null && start - e.changedTouches[0].clientY > 12) loadIfListFits(e.currentTarget);
        }}
      >
        <div
          role="status"
          className={cn(
            'px-2.5 text-text-3',
            showEmptyState ? 'absolute inset-0 flex items-center justify-center text-h4 font-normal' : 'mb-[3px] text-caption',
          )}
        >
          {waiting || query.isLoading ? (
            localize('conversationSearch.loading')
          ) : query.isError ? (
            <button type="button" onClick={() => void query.refetch()}>
              {localize('conversationSearch.retry')}
            </button>
          ) : first?.indexing ? (
            localize('conversationSearch.indexing')
          ) : showEmptyState ? (
            localize('conversationSearch.empty')
          ) : !keyword ? (
            localize('conversationSearch.recent')
          ) : (
            localize('conversationSearch.count', { count: first?.total ?? 0 })
          )}
        </div>
        <div id="conversation-results" role="listbox" aria-label={localize('conversationSearch.label')}>
          {hits.map((hit, i) => {
            const Icon = hit.flow_type === 20 ? Outlined.Research : Outlined.Dialogue;
            return (
              <div
                role="option"
                id={'hit-' + i}
                aria-selected={i === selected}
                key={hit.chat_id}
                onMouseMove={() => {
                  setActive(i);
                  setKeyboardActive(false);
                }}
                onMouseLeave={() => {
                  if (!keyboardActive) setActive(-1);
                }}
                onClick={() => open(hit)}
                className={cn(
                  'flex cursor-default items-center gap-2 rounded-lg px-2.5 py-2.5 text-body hover:bg-fill-1',
                  i === selected && 'bg-fill-1',
                )}
              >
                <span className="flex h-6 w-7 shrink-0 items-center justify-center text-text-2">
                  <Icon size={16} />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate">{highlight(hit.title, keyword)}</span>
                    {(hit.project || hit.app) && (
                      <span className="flex max-w-[40%] shrink-0 items-center gap-1 rounded bg-fill-2 px-1.5 text-[11px] leading-[18px] text-text-2">
                        {hit.project ? (
                          <Outlined.FolderClose className="size-3 shrink-0" />
                        ) : (
                          <Outlined.Application className="size-3 shrink-0" />
                        )}
                        <span className="truncate">{hit.project || hit.app}</span>
                      </span>
                    )}
                  </div>
                  {keyword && hit.snippet && (
                    <div className="mt-0.5 truncate text-caption text-text-3">
                      {highlight(hit.snippet, keyword)}
                    </div>
                  )}
                </div>
                <ConversationHistoryDate
                  updatedAt={hit.updated}
                  className="shrink-0 text-caption text-text-3"
                />
              </div>
            );
          })}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-1 border-t border-border-base px-5 py-3 text-caption text-text-3">
        <kbd className={keyClass}><Outlined.ArrowUp size={12} aria-hidden /><span className="sr-only">↑</span></kbd>
        <kbd className={keyClass}><Outlined.ArrowDown size={12} aria-hidden /><span className="sr-only">↓</span></kbd>
        {localize('conversationSearch.switch')}
        <kbd className={cn(keyClass, 'ml-3')}><Outlined.CornerDownLeft size={12} aria-hidden /><span className="sr-only">Enter</span></kbd>
        {localize('conversationSearch.open')}
        <kbd className={cn(keyClass, 'ml-3')}>esc</kbd>
        {localize('conversationSearch.close')}
      </div>
    </DialogContent>
  );
}
