import { ModuleCardSkeletons } from '~/components/ModuleHome/ModuleCardSkeletons';
import { useConfirm } from "~/Providers";
import { KnowledgeDeletionDialog } from "./SpaceDetail/KnowledgeDeletionDialog";
import { useScrollRevealRef } from '~/hooks/useScrollRevealRef';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useReducedMotion } from 'framer-motion';
import { Button as ProductButton, Tabs, TooltipProvider } from '@bisheng/ui';
import { MODULE_HOME_BODY, MODULE_HOME_COLUMN, MODULE_HOME_EDGE_SCROLL, MODULE_HOME_FRAME, MODULE_HOME_TOOLBAR, ModuleHomeHeader } from '~/components/ModuleHome';
import { ExpandableSearchField } from '~/components/ui/ExpandableSearchField';
import cn from '~/utils/cn';
import { USE_PRODUCT_COMPONENTS } from './home/vnext/componentMode';
import { Filled, Outlined } from 'bisheng-icons';
import type { KnowledgeSpace } from '~/api/knowledge';
import { showApiError } from '~/api/request';
import { useLocalize, useWorkbenchMenuNames } from '~/hooks';
import { useKnowledgeSpaceSearch } from './hooks/useKnowledgeSpaceSearch';
import { useKnowledgeSpaceLists } from './hooks/useKnowledgeSpaceLists';
import { useKnowledgeSpaceActions, type KnowledgeSpaceAction } from './hooks/useKnowledgeSpacePermissions';
import { useSpaceActions } from './hooks/useSpaceActions';
import { KnowledgeHomeSort } from './home/vnext/KnowledgeHomeSort';
import { KnowledgeHomeCard } from './home/vnext/KnowledgeHomeCard';
import { KnowledgeHomeEmptyState } from './home/vnext/KnowledgeHomeEmptyState';
import { KNOWLEDGE_HOME_BATCH_SIZE, KnowledgeHomeGrid } from './home/vnext/KnowledgeHomeGrid';
import { useKnowledgeHomeSort } from './home/vnext/useKnowledgeHomeSort';
import { groupHomeSpaces, homeTimestamp, mergePinnedOrder, sortHomeSpaces, type HomeCategory, type HomeSpace } from './home/vnext/homeSpaces';
import tokens from './home/vnext/tokens.module.css';
import styles from './home/vnext/KnowledgeHomeNext.module.css';

interface KnowledgeHomePageProps {
  enabled?: boolean;
  category?: HomeCategory;
  onCategoryChange?: (category: HomeCategory) => void;
  onSpaceSelect: (space: KnowledgeSpace | null) => void;
  onCreateSpace: () => void;
  onSpaceSettings: (space: KnowledgeSpace) => void;
  onKnowledgeSquare: () => void;
}

const categories: HomeCategory[] = ['all', 'department', 'created', 'joined'];
/** Stable hooks for UI smoke scripts. */
const KNOWLEDGE_HOME_TAB_TEST_IDS: Record<HomeCategory, string> = {
  all: 'kspace-tab-all',
  department: 'kspace-tab-department',
  created: 'kspace-tab-created',
  joined: 'kspace-tab-joined',
};
const categoryIcons = { department: Filled.Departure, created: Filled.Person, joined: Filled.Tag };
const EMPTY_ACTIONS: KnowledgeSpaceAction[] = [];

export function KnowledgeHomePage({ enabled = true, category: controlledCategory, onCategoryChange, onSpaceSelect, onCreateSpace, onSpaceSettings, onKnowledgeSquare }: KnowledgeHomePageProps) {
  const localize = useLocalize();
  const confirm = useConfirm();
  const menuNames = useWorkbenchMenuNames();
  const tabsRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const scrollRevealRef = useScrollRevealRef<HTMLDivElement>();
  const setScrollRef = useCallback((node: HTMLDivElement | null) => {
    scrollRef.current = node;
    scrollRevealRef(node);
  }, [scrollRevealRef]);
  const [localCategory, setLocalCategory] = useState<HomeCategory>('all');
  const [search, setSearch] = useState('');
  const category = controlledCategory ?? localCategory;
  const keyword = search.trim().toLowerCase();
  const searchLabel = localize('com_knowledge.home_next.search_by_name');
  const handleCategoryChange = (next: HomeCategory) => {
    if (controlledCategory === undefined) setLocalCategory(next);
    onCategoryChange?.(next);
  };
  const handleSearchChange = (value: string) => {
    setSearch(value);
    if (!keyword && value.trim() && category !== 'all') handleCategoryChange('all');
  };
  useLayoutEffect(() => {
    // The shared tab strip generates trigger IDs; link the external scroll panel to them.
    const tab = tabsRef.current?.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]');
    const panel = panelRef.current;
    const panelId = tab?.getAttribute('aria-controls');
    if (tab && panel && panelId) {
      panel.id = panelId;
      panel.setAttribute('aria-labelledby', tab.id);
    }
  }, [category]);
  const [sort, setSort] = useKnowledgeHomeSort();
  const searchPage = useKnowledgeSpaceSearch(keyword, category, sort, enabled);
  const browseOrder = useRef(sort);
  useEffect(() => { if (!keyword) browseOrder.current = sort; }, [sort, keyword]);
  const order = keyword ? browseOrder.current : sort;
  const lists = useKnowledgeSpaceLists({
    enabled, mineOrder: order, joinedOrder: order, departmentOrder: order,
  });
  const groups = useMemo(() => groupHomeSpaces(
    lists.mine.data ?? [], lists.joined.data ?? [], lists.department.data ?? [],
  ), [lists.mine.data, lists.joined.data, lists.department.data]);
  const results = keyword ? searchPage.groups : groups;
  // The old initial lists used update_time, including when cards were sorted by creation date.
  const pinnedIds = useMemo(() => [groups.department, groups.created, groups.joined].flatMap((group) =>
    group.filter(({ space }) => space.isPinned)
      .sort((a, b) => homeTimestamp(b.space.updatedAt) - homeTimestamp(a.space.updatedAt) || Number(b.space.id) - Number(a.space.id))
      .map(({ space }) => space.id)), [groups]);
  const [pinOrder, setPinOrder] = useState<readonly string[]>([]);
  const stablePinOrder = useMemo(() => mergePinnedOrder(pinOrder, pinnedIds), [pinOrder, pinnedIds]);
  useEffect(() => { setPinOrder((previous) => mergePinnedOrder(previous, pinnedIds)); }, [pinnedIds]);
  const sources = useMemo(() => ({ department: lists.department, created: lists.mine, joined: lists.joined }),
    [lists.department, lists.mine, lists.joined]);
  const remaining = Object.values(sources).filter((list) => list.hasNextPage);
  // Browsing still needs all active rows for browser collation.
  const needAll = sort === 'name';
  const { cutoff, loadMore: browseMore } = useMemo(() => {
    if (keyword) return { cutoff: -Infinity, loadMore: undefined };
    const active = category === 'all' ? Object.values(sources) : [sources[category]];
    const pending = active.filter((list) => list.hasNextPage).map((list) => {
      const last = list.data?.[list.data.length - 1];
      const time = last && !last.isPinned ? homeTimestamp(sort === 'create_time' ? last.createdAt : last.updatedAt) : Infinity;
      return { list, time };
    });
    // SQL uses descending IDs on ties. Withhold the boundary timestamp until all
    // its rows are available for the home page's ascending numeric ID tie-break.
    const cutoff = Math.max(...pending.map(({ time }) => time));
    const loadMore = pending.length && !lists.error ? () => {
      for (const { list, time } of pending) {
        if (needAll || time === cutoff) void list.loadMore?.();
      }
    } : undefined;
    return { cutoff, loadMore };
  }, [sources, keyword, category, sort, lists.error, needAll]);
  const loadMore = keyword ? searchPage.loadMore : browseMore;
  const visible = useMemo(() => {
    if (needAll && cutoff !== -Infinity) return [];
    const sorted = sortHomeSpaces(results[category], keyword ? 'server' : sort, stablePinOrder);
    return cutoff === -Infinity ? sorted : sorted.filter(({ space }) =>
      space.isPinned || homeTimestamp(sort === 'create_time' ? space.createdAt : space.updatedAt) > cutoff);
  }, [results, category, sort, stablePinOrder, cutoff, needAll, keyword]);
  useEffect(() => {
    if (!visible.length) loadMore?.();
  }, [visible.length, loadMore]);
  const count = (key: HomeCategory) => {
    if (keyword && (searchPage.hasMore || (category !== 'all' && key !== category))) return undefined;
    if (keyword || !remaining.length) return results[key].length;
    if (key !== 'all') return sources[key].total ?? results[key].length;
    return results.all.length + remaining.reduce((sum, list) =>
      sum + Math.max(0, (list.total ?? 0) - (list.data?.length ?? 0)), 0);
  };
  useLayoutEffect(() => {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [category, keyword]);
  const reduceMotion = useReducedMotion();
  // Layout animations measure each card before and after a reorder. Keep that
  // work bounded even when switching between a small category and All.
  const animateLayout = !reduceMotion && results.all.length <= KNOWLEDGE_HOME_BATCH_SIZE;
  const layoutOrder = useMemo(
    () => animateLayout ? visible.map(({ space }) => space.id).join('|') : undefined,
    [animateLayout, visible],
  );
  const [movingSpaceId, setMovingSpaceId] = useState<string | null>(null);
  useEffect(() => {
    if (!movingSpaceId) return;
    const timer = window.setTimeout(() => setMovingSpaceId(null), 1100);
    return () => window.clearTimeout(timer);
  }, [movingSpaceId]);
  const ids = useMemo(() => results.all.map(({ space }) => space.id), [results]);
  const permissions = useKnowledgeSpaceActions(ids);
  const [pending, setPending] = useState<Set<string>>(new Set());
  const pendingRef = useRef(new Set<string>());
  // Retain non-matching pins for the per-group limit and include hits beyond the browse prefix.
  const actionSpaces = (key: Exclude<HomeCategory, 'all'>) =>
    keyword ? [...new Map([...groups[key], ...results[key]].map(({ space }) => [space.id, space])).values()]
      : groups[key].map(({ space }) => space);
  const actions = useSpaceActions({
    createdSpaces: actionSpaces('created'),
    joinedSpaces: actionSpaces('joined'),
    departmentSpaces: actionSpaces('department'),
    onSpaceSelect, onActiveSpaceUpdate: () => undefined,
  });
  const { error, retry } = keyword ? searchPage : lists;
  const loading = keyword ? searchPage.loading : lists.mine.isLoading || lists.joined.isLoading || lists.department.isLoading ||
    (!!loadMore && !visible.length);
  const resolved = !loading && !error;
  const empty = resolved && visible.length === 0;
  const refreshing = keyword ? searchPage.refreshing : lists.mine.isFetching || lists.joined.isFetching || lists.department.isFetching;

  const handleAction = async (item: HomeSpace, action: 'pin' | 'delete' | 'leave') => {
    const { space, source } = item;
    if (pendingRef.current.has(space.id)) return;
    pendingRef.current.add(space.id);
    setPending(new Set(pendingRef.current));
    try {
      if (action === 'pin') {
        // Retain ranks on unpin so a failed optimistic unpin returns to its original place.
        // A new pin intent always leads, including when re-pinning a previously unpinned item.
        if (!space.isPinned) setPinOrder((previous) => [space.id, ...mergePinnedOrder(previous, pinnedIds).filter((id) => id !== space.id)]);
        if (animateLayout) setMovingSpaceId(space.id);
        await actions.handlePinSpace(space.id, !space.isPinned, source);
      }
      else if (action === 'leave') {
        const ok = await confirm({
          title: localize('com_knowledge.prompt'),
          description: localize('com_knowledge.confirm_exit_space'),
          confirmText: localize('com_knowledge.exit'),
          cancelText: localize('com_knowledge.cancel'),
        });
        if (ok) await actions.handleLeaveSpace(space.id);
      }
      else if (action === 'delete' && source !== 'joined') await actions.handleDeleteSpace(space.id);
    } finally {
      pendingRef.current.delete(space.id);
      setPending(new Set(pendingRef.current));
    }
  };

  const renderCard = (item: HomeSpace, index: number) => {
    const id = item.space.id;
    const allowed = permissions.actions[id] ?? EMPTY_ACTIONS;
    const isPending = pending.has(id);
    const moving = movingSpaceId === id;
    return <KnowledgeHomeCard key={id} item={item} moving={moving} layoutOrder={layoutOrder}
      layoutDelay={animateLayout && !moving ? Math.min(index * .02, .12) : 0}
      pending={isPending} permissions={allowed} permissionsLoading={permissions.isSpaceActionsPending(id)}
      onMenuOpen={() => { void permissions.ensureSpaceActions(id); }}
      onSelect={onSpaceSelect}
      onEdit={() => {
        if (!pendingRef.current.has(id) && (allowed.includes('edit') || allowed.includes('manage_permission'))) {
          onSpaceSettings(item.space);
        }
      }}
      onAction={(action) => { void handleAction(item, action).catch(showApiError); }} />;
  };

  return (
    <section className={cn(MODULE_HOME_FRAME, MODULE_HOME_EDGE_SCROLL, tokens.scope, styles.page)} aria-label={menuNames.knowledge}>
      <ModuleHomeHeader title={menuNames.knowledge}>
        {USE_PRODUCT_COMPONENTS ? <ProductButton type="button" color="primary" variant="solid" size="medium"
          data-product-control disabled={!enabled} onClick={onCreateSpace} data-testid="kspace-create">
          <Outlined.Plus aria-hidden />{localize('com_knowledge.create_knowledge_space')}
        </ProductButton> : <button type="button" className={styles.primaryButton} disabled={!enabled} onClick={onCreateSpace} data-testid="kspace-create">
          <Outlined.Plus aria-hidden />{localize('com_knowledge.create_knowledge_space')}
        </button>}
      </ModuleHomeHeader>
      <div className={cn(MODULE_HOME_COLUMN, MODULE_HOME_TOOLBAR, styles.toolbar)}>
        <div ref={tabsRef} className={styles.productTabs}>
          <Tabs className="dsh-home-tabs" aria-label={menuNames.knowledge} size="medium" activeKey={category}
            onChange={(value) => {
              const next = categories.find((key) => key === value);
              if (next) handleCategoryChange(next);
            }}
            items={categories.map((key) => {
              const Icon = key !== 'all' ? categoryIcons[key] : undefined;
              return {
                key,
                testId: KNOWLEDGE_HOME_TAB_TEST_IDS[key],
                icon: Icon ? <Icon aria-hidden /> : undefined,
                label: localize(`com_knowledge.home_next.${key}`),
                badge: resolved ? count(key) : undefined,
              };
            })} />
        </div>
        <div className="ml-auto flex items-center gap-2">
          <ExpandableSearchField
            {...searchPage.inputProps}
            value={search}
            onChange={handleSearchChange}
            placeholder={searchLabel}
            aria-label={searchLabel}
            expandedWidthClassName="w-[min(220px,36vw)]"
            containerClassName="max-w-full"
            showClearButton
            clearButtonLabel={localize('com_ui_clear')}
            borderlessWhenCollapsed
            disabled={!enabled}
          />
          <span aria-hidden className="h-3 w-px shrink-0 bg-fill-3" />
          <KnowledgeHomeSort value={sort} onValueChange={setSort} />
        </div>
      </div>
      <div ref={setScrollRef} className={cn(MODULE_HOME_BODY, 'scroll-on-scroll flex min-h-0 w-full flex-1 flex-col items-center overflow-y-auto')}>
        <div ref={panelRef} role="tabpanel" tabIndex={0}
          aria-busy={loading || refreshing} className={cn(MODULE_HOME_COLUMN, styles.panel, empty && styles.emptyPanel)}>
          {error ? (
            <div className={styles.status} role="alert">
              <p>{localize('com_knowledge.home_next.load_error')}</p>
              <button type="button" className={styles.secondaryButton} onClick={retry}>{localize('com_ui_retry')}</button>
            </div>
          ) : loading ? <ModuleCardSkeletons kind="space" grid={styles.grid} />
            : empty ? (
              keyword ? <p className={styles.status} role="status">{localize('com_knowledge.no_matched_space')}</p>
                : <KnowledgeHomeEmptyState category={category}
                  onCreate={enabled ? onCreateSpace : undefined}
                  onOpenSquare={enabled ? onKnowledgeSquare : undefined} />
            ) : loadMore || results.all.length > KNOWLEDGE_HOME_BATCH_SIZE
              ? <KnowledgeHomeGrid key={`${category}:${sort}:${keyword}`} items={visible} loadMore={loadMore} renderCard={renderCard} scrollRef={scrollRef} />
              : <TooltipProvider><div className={styles.grid}>{visible.map(renderCard)}</div></TooltipProvider>}
        </div>
      </div>
      <KnowledgeDeletionDialog operation={actions.deletion} />
    </section>
  );
}
