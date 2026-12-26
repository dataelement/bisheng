import { Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { Bot, MessageCircleMore, Star, Workflow } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { useNavigate } from 'react-router-dom';
import { searchConversations, type ConversationHit } from '~/api/conversationSearch';
import { ConversationHistoryDate } from '~/components/Conversations/ConversationHistoryDate';
import { Dialog, DialogContent, DialogTitle } from '~/components/ui/Dialog';
import { useAuthContext, useLocalize } from '~/hooks';
import { cn } from '~/utils';

import { highlight } from '~/components/Conversations/highlight';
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
          className="flex size-[30px] shrink-0 items-center justify-center rounded-lg text-text-1 hover:bg-fill-2"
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
  const [active, setActive] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const waiting = composing || raw.trim() !== keyword;
  useEffect(() => {
    if (composing) return;
    const timer = setTimeout(
      () => {
        setKeyword(raw.trim());
        setActive(0);
        if (list.current) list.current.scrollTop = 0;
      },
      raw.trim() ? 300 : 0,
    );
    return () => clearTimeout(timer);
  }, [raw, composing]);
  const query = useInfiniteQuery({
    queryKey: ['personal-chat-search', scope, keyword],
    queryFn: ({ pageParam = 0, signal }) => searchConversations(keyword, pageParam, signal),
    getNextPageParam: (page) => page.next ?? undefined,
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
    if (query.hasNextPage && !query.isFetching && !waiting) void query.fetchNextPage();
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
  const selected = Math.min(active, hits.length - 1);
  const keyClass =
    'inline-flex h-5 min-w-6 items-center justify-center rounded border border-border-base px-1 font-sans text-caption text-text-2';
  return (
    <DialogContent
      close={false}
      aria-describedby={undefined}
      overlayClassName="bg-black/30 md:left-[240px]"
      className="flex h-[560px] max-h-[85dvh] w-[calc(100%-24px)] max-w-[640px] flex-col gap-0 overflow-hidden rounded-[14px] border-0 bg-white p-0 text-text-1 shadow-xl sm:rounded-[14px] md:left-[calc(50%+120px)] md:w-[calc(100%-272px)] md:top-[min(50%,376px)]"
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
              open(hits[selected]);
            }
            if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
            e.preventDefault();
            const next = Math.max(0, Math.min(hits.length - 1, selected + (e.key === 'ArrowUp' ? -1 : 1)));
            setActive(next);
            list.current?.querySelector('#hit-' + next)?.scrollIntoView({ block: 'nearest' });
            if (next >= hits.length - 2) load();
          }}
        />
        <button type="button" className={keyClass} onClick={onClose}>
          esc
        </button>
      </div>
      <div
        ref={list}
        className="min-h-0 flex-1 overflow-y-auto px-2 pt-4 scrollbar-hide"
        onScroll={(e) => {
          const node = e.currentTarget;
          if (node.scrollHeight - node.scrollTop - node.clientHeight < 80) load();
        }}
      >
        <div role="status" className="mb-[3px] px-2.5 text-caption text-text-3">
          {waiting || query.isLoading ? (
            localize('conversationSearch.loading')
          ) : query.isError ? (
            <button type="button" onClick={() => void query.refetch()}>
              {localize('conversationSearch.retry')}
            </button>
          ) : !keyword ? (
            localize('conversationSearch.recent')
          ) : first?.indexing ? (
            localize('conversationSearch.indexing')
          ) : !hits.length ? (
            localize('conversationSearch.empty')
          ) : (
            localize('conversationSearch.count', { count: first?.total ?? 0 })
          )}
        </div>
        <div id="conversation-results" role="listbox" aria-label={localize('conversationSearch.label')}>
          {hits.map((hit, i) => {
            const Icon =
              hit.flow_type === 20
                ? Star
                : hit.flow_type === 5
                  ? Bot
                  : hit.flow_type === 10
                    ? Workflow
                    : MessageCircleMore;
            return (
              <div
                role="option"
                id={'hit-' + i}
                aria-selected={i === selected}
                key={hit.chat_id}
                onMouseMove={() => setActive(i)}
                onClick={() => open(hit)}
                className={cn(
                  'flex cursor-pointer items-start gap-3 rounded-lg px-2.5 py-2.5 text-body',
                  i === selected && 'bg-fill-2',
                )}
              >
                <span
                  className={cn(
                    'mt-px flex size-7 shrink-0 items-center justify-center rounded-lg',
                    hit.flow_type === 20 ? 'bg-purple-100 text-purple-600' : 'bg-blue-500/10 text-blue-500',
                  )}
                >
                  <Icon size={14} />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate">{highlight(hit.title, keyword)}</span>
                    {(hit.project || hit.app) && (
                      <span className="flex max-w-[40%] shrink-0 items-center gap-1 rounded bg-fill-2 px-1.5 text-[11px] leading-[18px] text-text-2">
                        {hit.project ? (
                          <Outlined.FolderClose className="size-3 shrink-0" />
                        ) : (
                          <Icon size={12} />
                        )}
                        <span className="truncate">{hit.project || hit.app}</span>
                      </span>
                    )}
                  </div>
                  {hit.snippet && (
                    <div className="mt-0.5 truncate text-caption text-text-2">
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
      <div className="flex h-10 shrink-0 items-center gap-1 border-t border-border-base px-[18px] text-caption text-text-3">
        <kbd className={keyClass}>↑</kbd>
        <kbd className={keyClass}>↓</kbd>
        {localize('conversationSearch.switch')}
        <kbd className={cn(keyClass, 'ml-3')}>↵</kbd>
        {localize('conversationSearch.open')}
        <kbd className={cn(keyClass, 'ml-3')}>esc</kbd>
        {localize('conversationSearch.close')}
      </div>
    </DialogContent>
  );
}
