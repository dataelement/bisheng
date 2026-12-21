import { PageLoading } from "~/components/ui/icon/Loading/PageLoading";
import { ListRefresh } from '~/components/ui/icon/Loading/ListRefresh';
import { useCallback, useEffect, useRef, useState, type UIEvent } from 'react';
import { MODULE_HOME_BODY, MODULE_HOME_COLUMN } from '~/components/ModuleHome';
import { AgentCard } from './components/AgentCard';
import { appCardGridClassName } from './components/appCardStyles';
import { appCardLayoutDelay, useAppCardLayout } from './components/appCardMotion';
import { AppCenterIntro } from './components/AppCenterIntro';
import { AppEmptyState } from './components/AppEmptyState';
import { AppSearchBar } from './components/AppSearchBar';
import { AppTypeTabs } from './components/AppTypeTabs';
import { useAppCenter } from './hooks/useAppCenter';
import { useAppTypeCounts } from './hooks/useAppTypeCounts';
import { useLocalize, usePrefersMobileLayout } from '~/hooks';
import { cn } from '~/utils';

export function BishengApps() {
    const localize = useLocalize();
    const {
        apps,
        loading,
        refreshing,
        loadingMore,
        loadError,
        loadMoreError,
        hasMore,
        searchQuery,
        setSearchQuery,
        typeFilter,
        setTypeFilter,
        fetchApps,
        loadMore,
        togglePin,
        continueChat,
        shareApp,
    } = useAppCenter();
    const showEmpty = !loading && !loadError && apps.length === 0;

    // Each kind tab reports how many apps it holds, like the knowledge-space tabs.
    const typeCounts = useAppTypeCounts();

    // A type switch reflows the grid; the surviving cards glide to their new
    // slots (the knowledge-space card motion, see appCardMotion).
    const { animate: animateLayout, layoutOrder } = useAppCardLayout(apps.map((app) => app.id));

    const isMobileLayout = usePrefersMobileLayout();
    const appLastOriginKey = 'app-last-origin';
    const mainRef = useRef<HTMLElement | null>(null);
    const loadMoreSentinelRef = useRef<HTMLDivElement | null>(null);
    const loadMoreLockRef = useRef(false);
    const [isMainScrolling, setIsMainScrolling] = useState(false);
    const mainScrollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const triggerLoadMore = useCallback(() => {
        if (loadMoreLockRef.current || loading || loadingMore || loadMoreError || !hasMore) return;
        loadMoreLockRef.current = true;
        loadMore();
    }, [hasMore, loadMore, loadMoreError, loading, loadingMore]);

    const handleMainScroll = (event: UIEvent<HTMLElement>) => {
        setIsMainScrolling(true);
        if (mainScrollTimerRef.current) clearTimeout(mainScrollTimerRef.current);
        mainScrollTimerRef.current = setTimeout(() => {
            setIsMainScrolling(false);
            mainScrollTimerRef.current = null;
        }, 600);

        const node = event.currentTarget;
        if (node.scrollTop + node.clientHeight >= node.scrollHeight - 240) {
            triggerLoadMore();
        }
    };

    useEffect(() => {
        return () => {
            if (mainScrollTimerRef.current) clearTimeout(mainScrollTimerRef.current);
        };
    }, []);

    useEffect(() => {
        if (!loadingMore) loadMoreLockRef.current = false;
    }, [loadingMore]);

    useEffect(() => {
        const root = mainRef.current;
        const target = loadMoreSentinelRef.current;
        if (!root || !target) return;

        const observer = new IntersectionObserver(
            (entries) => {
                if (entries[0]?.isIntersecting) triggerLoadMore();
            },
            { root, rootMargin: '240px 0px', threshold: 0 },
        );
        observer.observe(target);
        return () => observer.disconnect();
    }, [apps.length, triggerLoadMore]);

    // Initial fetch
    useEffect(() => {
        fetchApps();
    }, [fetchApps]);

    // Entering app center should reset app-return origin to center.
    // This avoids stale "home-recommended" state on another machine/session
    // causing app-chat back action to jump to /c/new unexpectedly.
    useEffect(() => {
        try {
            sessionStorage.setItem(appLastOriginKey, 'center');
        } catch {
            // ignore storage failures
        }
    }, []);

    return (
        <div className="flex min-h-0 w-full flex-1 flex-col items-center">
            <div className={cn(MODULE_HOME_COLUMN, 'my-4 flex shrink-0 gap-3', isMobileLayout ? 'flex-col' : 'items-center justify-between')}>
                {/* Wide layouts show this intro beside the page title (AppCenter header);
                    the narrow shell owns the title, so the line stays above the tabs. */}
                {isMobileLayout ? <AppCenterIntro className="text-body-sm" /> : null}
                {/* Tabs yield width to the expanding search and scroll instead of pushing it out. */}
                <div className={cn('min-w-0', isMobileLayout ? 'shrink-0' : 'flex-1')}>
                    <AppTypeTabs className="dsh-home-tabs" value={typeFilter} onChange={setTypeFilter} counts={typeCounts} />
                </div>
                <div className="min-w-0 shrink-0">
                    <AppSearchBar query={searchQuery} onSearch={setSearchQuery} />
                </div>
            </div>

            <main
                ref={mainRef}
                className={cn(!showEmpty && MODULE_HOME_BODY, 'relative flex min-h-0 w-full flex-1 flex-col items-center overflow-x-hidden overflow-y-auto scroll-on-scroll')}
                onScroll={handleMainScroll}
                data-scrolling={isMainScrolling ? 'true' : 'false'}
            >
                <div className={cn(MODULE_HOME_COLUMN, 'flex flex-1 flex-col items-start gap-[14px]')}>
                    {loading && !refreshing ? (
                        <div className="flex w-full flex-1 flex-col items-center justify-center gap-3 text-text-3">
                            <PageLoading label={localize('com_list_loading')} />
                        </div>
                    ) : loadError ? (
                        <div className="flex w-full flex-1 items-center justify-center text-text-3">
                            <p className="text-[14px] font-normal">{localize('com_list_load_failed')}</p>
                        </div>
                    ) : apps.length === 0 ? (
                        <AppEmptyState searching={Boolean(searchQuery) || typeFilter !== 'all'} />
                    ) : (
                        <>
                            <div
                                aria-busy={refreshing}
                                data-testid="apps-recent-list"
                                className={cn(appCardGridClassName, 'relative w-full')}
                            >
                                {apps.map((agent, index) => (
                                    <AgentCard
                                        key={agent.id}
                                        agent={agent}
                                        isPinned={!!agent.is_pinned}
                                        onTogglePin={togglePin}
                                        onStartChat={continueChat}
                                        onShare={shareApp}
                                        layoutOrder={layoutOrder}
                                        layoutDelay={appCardLayoutDelay(animateLayout, index)}
                                    />
                                ))}
                            </div>
                            {/* The status row is always mounted, so a refresh reports itself
                                here without moving a single card. */}
                            <div ref={loadMoreSentinelRef} className="flex h-12 w-full items-center justify-center text-[12px] text-text-4">
                                {refreshing ? (
                                    <ListRefresh label={localize('com_list_loading')} />
                                ) : loadingMore ? (
                                    <ListRefresh label={localize('com_list_loading_more')} delay={false} />
                                ) : loadMoreError ? (
                                    localize('com_list_load_failed')
                                ) : !hasMore ? (
                                    localize('com_list_all_loaded')
                                ) : (
                                    ''
                                )}
                            </div>
                        </>
                    )}
                </div>
            </main>
        </div>
    );
}
