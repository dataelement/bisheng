import { Button, Input } from '@bisheng/ui';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, Network } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { Link } from 'react-router-dom';
import {
  readWikiGraph,
  readWikiPage,
  readWikiStatus,
  searchWiki,
  type WikiPage,
  type WikiScope,
} from '~/api/knowledgeProviderWiki';
import { useAuthContext, useLocalize } from '~/hooks';
import { ProviderWikiGraph, wikiTypeLabel } from './ProviderWikiGraph';

// An unavailable capability route is not proof of Native: a preparing external binding has no active generation yet.
type WikiDiscovery = { tenant: string } | null;
const fresh = { cacheTime: 0, retry: false, keepPreviousData: false } as const;

interface EntryProps { spaceId: string; canRead: boolean; discovery: WikiDiscovery; onOpen: () => void; compact?: boolean }

/** Header action: only an external (provider) space with a readable Wiki tenant exposes it. */
export function ProviderWikiEntry({ canRead, discovery, onOpen, compact }: EntryProps) {
  const { user } = useAuthContext();
  const localize = useLocalize();
  if (!user?.id || !canRead || !discovery) return null;
  return (
    <Button color="default" variant="outlined" iconOnly={compact} aria-label={localize('com_knowledge.wiki.title')} onClick={onOpen}>
      <Network className="size-4" />
      {!compact && localize('com_knowledge.wiki.title')}
    </Button>
  );
}

interface ViewProps { spaceId: string; spaceName: string; tenant: string; onClose: () => void }

/** Full-height Wiki surface: the space's own page view, not a modal, so the graph keeps its stage. */
export function ProviderWikiView({ spaceId, spaceName, tenant, onClose }: ViewProps) {
  const localize = useLocalize();
  const { user } = useAuthContext();
  const [revision, setRevision] = useState(0);
  const identity = JSON.stringify([user?.id, user?.role, user?.tenant_id, spaceId, tenant, revision]);
  const status = useQuery({
    ...fresh,
    queryKey: ['wiki-status', identity],
    queryFn: ({ signal }) => readWikiStatus(spaceId, tenant, signal),
    refetchInterval: 15000,
  });
  const proof = status.data;
  const state = status.isError ? 'query_failed' : proof?.state ?? 'unavailable';
  const refresh = () => setRevision(n => n + 1);
  return <div className="flex h-full min-h-0 min-w-0 flex-1 flex-col overflow-y-auto bg-white">
    <header className="shrink-0 px-5 pt-4 max-[767px]:px-4">
      <div className="flex items-center gap-3">
        <button type="button" onClick={onClose} aria-label={localize('com_ui_go_back')}
          className="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-text-2 transition-colors hover:bg-fill-1">
          <ArrowLeft className="size-4" />
        </button>
        <h1 className="text-h3 text-text-1">{localize('com_knowledge.wiki.title')}</h1>
      </div>
      <p className="mt-1 pl-11 text-caption text-text-3">{localize('com_knowledge.wiki.breadcrumb_root')} / {spaceName}</p>
      <p className="mt-1 pl-11 text-body text-text-2">{localize('com_knowledge.wiki.subtitle')}</p>
    </header>
    <div className="min-h-0 flex-1 px-5 pb-24 pt-4 max-[767px]:px-4">
      {proof?.state === 'ready' && !status.isError
        ? <WikiBrowser key={JSON.stringify([proof.tenant, proof.generation, identity])}
          scope={{ spaceId, tenant: proof.tenant, generation: proof.generation }} identity={identity} revision={revision} />
        : status.isLoading
          ? <p role="status" className="py-6 text-body text-text-2">{localize('com_list_loading')}</p>
          : state === 'unavailable'
            ? <p role="status" className="py-6 text-body text-text-2">{localize('com_knowledge.wiki.unavailable')}</p>
            : <div className="flex flex-col items-start gap-3 py-6">
              <p role="status" className="text-body text-text-2">{localize(`com_knowledge.wiki.${state}`)}</p>
              <Button color="default" variant="outlined" onClick={refresh}>{localize('com_knowledge.wiki.refresh')}</Button>
            </div>}
    </div>
  </div>;
}

interface BrowserProps { scope: WikiScope; identity: string; revision: number }

function WikiBrowser({ scope, identity, revision }: BrowserProps) {
  const localize = useLocalize();
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState('');
  const [filter, setFilter] = useState('');
  const [q, setQuery] = useState('');
  const [slug, setSlug] = useState('');
  // The parent recreates `scope` on every render; the query scope must stay
  // stable so switching nodes does not restart the graph/prefetch effects.
  const { spaceId, tenant, generation } = scope;
  const readScope = useMemo(() => ({ spaceId, tenant, generation }), [spaceId, tenant, generation]);
  const prefix = useMemo(
    () => ['wiki-read', identity, tenant, spaceId, generation, revision],
    [identity, tenant, spaceId, generation, revision],
  );
  const readPage = (target: string, signal?: AbortSignal) => readWikiPage(readScope, target, signal);
  const graph = useQuery({ ...fresh, queryKey: [...prefix, 'graph'], queryFn: ({ signal }) => readWikiGraph(readScope, signal) });
  const hits = useQuery({ ...fresh, enabled: !!q, queryKey: [...prefix, 'search', q], queryFn: ({ signal }) => searchWiki(readScope, q, signal) });
  // A provider page read takes seconds on a slow link, so an opened page stays
  // cached for the visit and the previous page keeps rendering while the next
  // one loads — fetching on every click made the panel feel like it hung.
  const page = useQuery({
    cacheTime: 5 * 60_000, keepPreviousData: true, retry: false, enabled: !!slug,
    queryKey: [...prefix, 'page', slug], queryFn: ({ signal }) => readPage(slug, signal),
  });
  const firstSlug = graph.data?.nodes[0]?.slug;
  useEffect(() => {
    // Warm the first node so the first click already has its detail.
    if (!firstSlug || slug) return;
    void queryClient.prefetchQuery({
      queryKey: [...prefix, 'page', firstSlug], cacheTime: 5 * 60_000,
      queryFn: ({ signal }) => readWikiPage(readScope, firstSlug, signal),
    });
  }, [firstSlug, slug, prefix, queryClient, readScope]);
  if (graph.isError || hits.isError || page.isError) return <p role="status" className="text-body text-text-2">{localize('com_knowledge.wiki.query_failed')}</p>;
  if (!graph.data) return <p role="status" className="text-body text-text-2">{localize('com_list_loading')}</p>;
  if (!graph.data.nodes.length) return <p role="status" className="text-body text-text-2">{localize('com_knowledge.wiki.empty')}</p>;
  const needle = filter.trim().toLowerCase();
  const hasMatch = !needle || graph.data.nodes.some(node => node.title.toLowerCase().includes(needle));
  return <div className="space-y-3">
    {q && (hits.isLoading ? <p role="status" className="text-body text-text-2">{localize('com_list_loading')}</p>
      : hits.data?.length ? <ul className="max-h-40 overflow-auto rounded-lg border border-border-base">
        {hits.data.map(hit => <li key={hit.slug} className="border-b border-border-base last:border-b-0">
          <button type="button" className="flex w-full items-center gap-2 px-3 py-2 text-left text-body text-text-1 hover:bg-fill-1"
            onClick={() => setSlug(hit.slug)}>
            <span className="truncate">{hit.title}</span>
            <span className="shrink-0 text-caption text-text-3">{localize(wikiTypeLabel(hit.page_type))}</span>
            <span className="truncate text-caption text-text-3">{hit.summary}</span>
          </button>
        </li>)}
      </ul> : <p role="status" className="text-body text-text-2">{localize('com_knowledge.wiki.no_matches')}</p>)}
    <div className="grid grid-cols-[minmax(0,1fr)_258px] items-stretch gap-3 max-[1090px]:grid-cols-1">
      <section className="min-w-0 overflow-hidden rounded-lg border border-border-base bg-white">
        <div className="flex items-center justify-between gap-2 border-b border-border-base px-3 py-2">
          <strong className="text-body text-text-1">
            {localize('com_knowledge.wiki.graph_count', { pages: graph.data.nodes.length, links: graph.data.edges.length })}
          </strong>
          <form className="w-52 max-w-full" onSubmit={event => { event.preventDefault(); setQuery(draft.trim()); }}>
            <Input type="search" value={draft} maxLength={512} aria-label={localize('com_knowledge.wiki.search')}
              placeholder={localize('com_knowledge.wiki.search')}
              onChange={event => { setDraft(event.target.value); setFilter(event.target.value); setQuery(''); }} />
          </form>
        </div>
        <div className="relative">
          <ProviderWikiGraph graph={graph.data} selected={slug} query={filter} onSelect={setSlug} />
          {!hasMatch && <p className="pointer-events-none absolute left-1/2 top-3 -translate-x-1/2 rounded-md border border-border-base bg-white px-3 py-2 text-caption text-text-3">
            {localize('com_knowledge.wiki.no_matches')}
          </p>}
        </div>
      </section>
      <aside className="min-w-0 overflow-hidden rounded-lg border border-border-base bg-white">
        <div className="border-b border-border-base px-3.5 py-3 text-body font-semibold text-text-1">{localize('com_knowledge.wiki.detail')}</div>
        <div className="p-3.5">
          {page.data ? <WikiDetail page={page.data} spaceId={scope.spaceId}
            nodes={new Map(graph.data.nodes.map(n => [n.slug, n]))} onSelect={setSlug} />
            : <p className="text-body text-text-3">{localize('com_knowledge.wiki.select_hint')}</p>}
        </div>
      </aside>
    </div>
  </div>;
}

interface DetailProps { page: WikiPage; spaceId: string; nodes: Map<string, { title: string; page_type: string }>; onSelect: (slug: string) => void }

function WikiDetail({ page, spaceId, nodes, onSelect }: DetailProps) {
  const localize = useLocalize();
  const related = [...new Set([...page.in_links, ...page.out_links])];
  return <article className="space-y-3 text-body text-text-1">
    <span className="inline-block rounded bg-[#e8f3ff] px-1.5 py-1 text-caption text-[#1456db]">{localize(wikiTypeLabel(page.page_type))}</span>
    <h2 className="text-h4">{page.title}</h2>
    <p className="whitespace-pre-line text-caption leading-6 text-text-3">{page.summary}</p>
    <ReactMarkdown className="prose max-w-none break-words" skipHtml disallowedElements={['img', 'a']} unwrapDisallowed>{page.content}</ReactMarkdown>
    {!!page.sources.length && <section>
      <h3 className="mb-1.5 text-body font-semibold text-text-1">{localize('com_knowledge.wiki.sources')}</h3>
      <ul className="space-y-1 rounded-md bg-[#f5f8fe] p-2 text-caption">
        {page.sources.map((id, index) => <li key={index}>{id === null ? <span className="text-text-3">{localize('com_knowledge.wiki.restricted')}</span>
          : <Link className="text-[#1456db] hover:underline" to={`/knowledge/file/${id}?spaceId=${encodeURIComponent(spaceId)}`}>{localize('com_knowledge.wiki.source_file', { id })}</Link>}</li>)}
      </ul>
    </section>}
    {!!related.length && <section aria-label={localize('com_knowledge.wiki.related')}>
      <h3 className="mb-1 text-body font-semibold text-text-1">{localize('com_knowledge.wiki.related_count', { count: related.length })}</h3>
      {related.map(link => <button key={link} type="button" onClick={() => onSelect(link)}
        className="flex w-full items-center justify-between gap-2 py-1.5 text-left text-caption text-text-1 hover:underline">
        <span className="truncate text-text-3">{nodes.get(link)?.title ?? link}</span>
        <span className="shrink-0">{localize(wikiTypeLabel(nodes.get(link)?.page_type ?? 'page'))}</span>
      </button>)}
    </section>}
  </article>;
}
