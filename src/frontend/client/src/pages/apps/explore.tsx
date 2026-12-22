import { ArrowLeft } from "lucide-react";
import { Outlined } from "bisheng-icons";
import { Button, StateView } from "@bisheng/ui";
import { PageLoading } from "~/components/ui/icon/Loading/PageLoading";
import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useToastContext } from "~/Providers";
import { getChatOnlineApi, getUncategorized, recordUsedAppApi } from "~/api/apps";
import { NotificationSeverity } from "~/common";
import { EmptyStateIllustration } from "~/components/illustrations";
import { useAuthContext, useFinePointer, useLocalize } from "~/hooks";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import { MODULE_SQUARE_GRID, MODULE_SQUARE_LIST, MODULE_SQUARE_SCROLL, MODULE_SQUARE_TOOLBAR } from "~/components/ModuleHome";
import { SquareBanner } from "~/pages/square/SquareBanner";
import { cn, copyText } from "~/utils";
import { type AppTypeFilter, flowTypeForFilter, HOSTED_APP_FLOW_TYPE } from "./appTypes";
import { getAppShareUrl, hasAppShareEntry } from "./appUtils";
import { AppTypeTabs } from "./components/AppTypeTabs";
import { AgentCard } from "./components/AgentCard";
import { appCardLayoutDelay, useAppCardLayout } from "./components/appCardMotion";
import { AppSearchBar } from "./components/AppSearchBar";
import { AgentNavigation, type AppCategoryId } from "./components/AgentNavigation";
import { squareTypePath } from "~/pages/square/squarePaths";

const appFlowOriginKey = (flowId: string) => `app-flow-origin:${flowId}`;
const appLastOriginKey = "app-last-origin";
const ALL_TAGS = -1;
const PAGE_SIZE = 20;

export function ExplorePlaza() {
  const [searchQuery, setSearchQuery] = useState("");
  const [category, setCategory] = useState<AppCategoryId>("all");
  const [typeFilter, setTypeFilter] = useState<AppTypeFilter>("all");
  const [agents, setAgents] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState(false);

  // Cursor pagination state.
  const [hasMore, setHasMore] = useState(true);
  const cursorRef = useRef<string | null>(null);
  const loaderRef = useRef<HTMLDivElement>(null);
  const loadMoreLockRef = useRef(false);
  // Bumped by every first-page request. A response whose ticket no longer
  // matches has been superseded by a newer tab/keyword and is discarded.
  const listSeqRef = useRef(0);

  /** A keyword typed from an empty box searches every kind, as the knowledge home tabs do. */
  const handleSearchChange = (value: string) => {
    if (!searchQuery.trim() && value.trim()) setTypeFilter("all");
    setSearchQuery(value);
  };

  const navigate = useNavigate();
  const location = useLocation();
  const isUnifiedSquare = location.pathname === "/square";
  const { showToast } = useToastContext();
  const localize = useLocalize();
  const { data: bsConfig } = useGetBsConfig();
  const { user } = useAuthContext();
  const canHover = useFinePointer();
  const bannerTitle = bsConfig?.applicationCenterWelcomeMessage?.trim() || localize("com_app_center_welcome");
  const bannerDescription =
    bsConfig?.applicationCenterDescription?.trim() || localize("com_app_center_description");

  // A type switch reflows the grid; the surviving cards glide to their new
  // slots (the knowledge-space card motion, see appCardMotion).
  const { animate: animateLayout, layoutOrder } = useAppCardLayout(agents.map((agent) => agent.id));

  // Fetch one cursor page. `cursor === null` starts a fresh list (first page).
  const fetchAgents = useCallback(
    async (query: string, tab: AppCategoryId, cursor: string | null, isAppend: boolean) => {
      const seq = isAppend ? listSeqRef.current : ++listSeqRef.current;
      setLoadError(false);
      if (isAppend) setLoadingMore(true);
      else {
        setLoading(true);
        setLoadingMore(false);
      }
      try {
        const keyword = query.trim();
        const tagId = !keyword && typeof tab === "number" ? tab : ALL_TAGS;
        const flowType = flowTypeForFilter(typeFilter);
        const result = !keyword && tab === "uncategorized"
          ? await getUncategorized(cursor, PAGE_SIZE, undefined, flowType, !canHover)
          : await getChatOnlineApi(cursor, keyword, tagId, PAGE_SIZE, "visible", flowType, !canHover);

        if (seq !== listSeqRef.current) return;
        const pageData = result.list || [];
        if (result.hasMore && (!pageData.length || !result.nextCursor || result.nextCursor === cursor)) {
          throw new Error("App pagination did not advance");
        }

        const formattedResults = pageData.map((item: any) => ({
          ...item,
          id: item.id || item.agentId || item.flowId,
          // Normalize so the shared AgentCard (which reads flow_type) renders correctly.
          flow_type: item.flow_type ?? item.type,
          listSeq: seq,
        }));

        setAgents((prev) => {
          if (!isAppend) return formattedResults;
          // A cursor page can repeat an app the list already shows; the cards key
          // on the app id (so the layout animation can follow them across a tab
          // switch), which needs one row per app.
          const seen = new Set(prev.map((app) => String(app.id)));
          return [...prev, ...formattedResults.filter((app) => !seen.has(String(app.id)))];
        });
        cursorRef.current = result.nextCursor;
        setHasMore(!!result.hasMore);
      } catch (error) {
        console.error("Failed to fetch agents:", error);
        if (seq !== listSeqRef.current) return;
        if (!isAppend) setAgents([]);
        // The observer must wait for an explicit retry after a failed page.
        setLoadError(true);
        setHasMore(false);
      } finally {
        // A response from an old filter cannot clear the current page's
        // loading flags, including an append started after a new search.
        if (seq === listSeqRef.current) {
          if (isAppend) setLoadingMore(false);
          else setLoading(false);
        }
      }
    },
    [canHover, typeFilter],
  );

  useEffect(() => {
    cursorRef.current = null;
    setHasMore(true);
    loadMoreLockRef.current = false;
    void fetchAgents(searchQuery, category, null, false);
  }, [searchQuery, category, fetchAgents, user?.id, user?.tenant_id, user?.role]);

  useEffect(() => {
    if (!loadingMore) {
      loadMoreLockRef.current = false;
    }
  }, [loadingMore]);

  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        const target = entries[0];
        if (
          target.isIntersecting &&
          !loading &&
          !loadingMore &&
          !loadError &&
          hasMore &&
          cursorRef.current !== null &&
          !loadMoreLockRef.current
        ) {
          loadMoreLockRef.current = true;
          void fetchAgents(searchQuery, category, cursorRef.current, true);
        }
      },
      { threshold: 0, rootMargin: "400px 0px" },
    );

    if (loaderRef.current) {
      observer.observe(loaderRef.current);
    }

    return () => observer.disconnect();
  }, [loading, loadingMore, loadError, hasMore, searchQuery, category, fetchAgents]);

  const handleCardClick = (agent: any) => {
    const flowId = agent.id;
    const flowType = agent.flow_type || agent.type;
    if (flowType === HOSTED_APP_FLOW_TYPE) {
      // Hosted apps live outside this SPA at `/apps/{slug}` (served by the
      // app proxy). Open them in a NEW tab so the app square stays put and
      // the user can return to it — a same-tab navigation left them with no
      // way back.
      //
      // The URL must be the bare origin-absolute path: no router basename,
      // no `__APP_ENV__.BASE_URL`, no `/workspace` prefix (each of those
      // 404s). `noopener` stops the app from reaching back into this tab via
      // `window.opener` — it may run arbitrary code.
      //
      // Open FIRST, synchronously inside the click gesture, or the popup is
      // blocked. Then record the open for "recently used" as fire-and-forget:
      // this tab does not navigate, so the request is not cancelled and need
      // not be awaited (hosted apps have no MessageSession to infer use from).
      window.open(`/apps/${agent.slug}`, "_blank", "noopener");
      recordUsedAppApi(String(flowId)).catch(() => {});
      return;
    }
    const returnTo = isUnifiedSquare ? squareTypePath("apps") : "/apps/explore";
    try {
      sessionStorage.setItem(appFlowOriginKey(String(flowId)), "explore");
      sessionStorage.setItem(appLastOriginKey, "explore");
    } catch {
      // ignore storage failures
    }
    // Enter without chatId — AppChatEntry will resolve to most recent conversation,
    // or create a new one if the user has no conversations for this app yet.
    navigate(`/app/${flowId}/${flowType}?from=explore&returnTo=${encodeURIComponent(returnTo)}`, {
      state: { appSurfaceReturn: returnTo },
    });
  };

  const handleShare = async (agent: any) => {
    if (agent.can_share !== true || !hasAppShareEntry(agent)) return;
    const shareUrl = getAppShareUrl(agent.id, agent.flow_type, agent.slug);
    try {
      await copyText(shareUrl);
      showToast?.({
        message: localize("com_app_share_link_copied"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch {
      showToast?.({
        message: localize("com_app_share_link_copy_failed"),
        severity: NotificationSeverity.WARNING,
      });
    }
  };

  return (
    <div
      className={cn(
        "relative flex h-full min-h-0 w-full flex-1 flex-col items-center overflow-hidden bg-white",
        // Mobile explore is not innerScrollShell in MainLayout (h-auto shell) and
        // html/body scrolling is globally disabled (WebView bottom-strip fix in
        // index.html), so h-full/flex-1 collapse to content height and nothing can
        // scroll. Pin the page to one viewport tall on mobile so <main>'s
        // overflow-y-auto becomes the scroller (also gives empty/loading states a
        // real height to center against).
        "max-[767px]:h-[100dvh]",
      )}
    >
      <SquareBanner title={bannerTitle} description={bannerDescription}>
        {/* The unified square owns navigation; only the standalone mobile page needs a back button. */}
        {!isUnifiedSquare && (
          <div className="absolute left-4 top-4 z-10 md:hidden">
            <Button
              variant="ghost"
              onClick={() => navigate("/apps")}
              className="h-8 w-8 rounded-md border border-[#E5E6EB] bg-white p-0 text-[#4E5969] fine-pointer:hover:bg-[#F7F8FA] fine-pointer:hover:text-blue-500"
            >
              <ArrowLeft className="size-3.5" />
            </Button>
          </div>
        )}
      </SquareBanner>

      <div className={`${MODULE_SQUARE_TOOLBAR} z-10 flex-col gap-3`}>
        <div className="flex w-full items-center justify-between gap-3 max-[576px]:flex-col max-[576px]:items-stretch">
          <div className="order-2 shrink-0 max-[576px]:order-1">
            <AppSearchBar square query={searchQuery} onSearch={handleSearchChange} />
          </div>
          <AppTypeTabs
            className="order-1 min-w-0 max-[576px]:order-2"
            value={typeFilter}
            onChange={setTypeFilter}
          />
        </div>
        <div className="w-full">
          <AgentNavigation
            activeCategory={category}
            searchActive={!!searchQuery.trim()}
            onCategoryChange={(id) => {
              setCategory(id);
              setSearchQuery("");
            }}
          />
        </div>
      </div>

      <main className={MODULE_SQUARE_SCROLL}>
        <div className={MODULE_SQUARE_LIST}>
          <div className={MODULE_SQUARE_GRID}>
            {agents.map((agent, idx) => (
              <AgentCard
                // A stable key per app: a position-based key would remount the card
                // on every reorder and the layout animation could never run.
                key={String(agent.id)}
                agent={agent}
                onStartChat={handleCardClick}
                onShare={loading ? undefined : handleShare}
                listSeq={agent.listSeq}
                layoutOrder={layoutOrder}
                layoutDelay={appCardLayoutDelay(animateLayout, idx)}
              />
            ))}
          </div>

          {/* 滚动触发器 & 加载状态显示 */}
          <div
            ref={loaderRef}
            className={cn(
              "flex w-full flex-col items-center",
              agents.length === 0 ? "flex-1" : "py-10",
            )}
          >
            {agents.length === 0 && <div className="flex-1" aria-hidden />}
            {loading && agents.length === 0 ? (
              <div className="flex flex-col items-center gap-3">
                <PageLoading label={localize("com_app_explore_loading_more")} />
              </div>
            ) : loading || loadingMore ? (
              <div className="flex items-center gap-2">
                <Outlined.Loading aria-hidden="true" size={16} className="shrink-0 animate-spin text-text-3" />
                <span className="text-sm font-['PingFang_SC'] text-text-3">
                  {localize("com_app_explore_loading_more")}
                </span>
              </div>
            ) : null}
            {!loading && !loadingMore && loadError && (
              <div role="alert">
                <StateView
                  size="panel"
                  title={localize("com_list_load_failed")}
                  action={
                    <Button
                      color="default"
                      variant="outlined"
                      onClick={() => {
                        void fetchAgents(searchQuery, category, cursorRef.current, cursorRef.current !== null);
                      }}
                    >
                      {localize("com_ui_retry")}
                    </Button>
                  }
                />
              </div>
            )}
            {!hasMore && !loadError && agents.length > 0 && (
              <p className="text-text-4 text-[12px] font-['PingFang_SC'] mt-4">
                {localize("com_app_explore_end_of_list")}
              </p>
            )}
            {!loading && !loadError && agents.length === 0 && (
              <div className="flex flex-col items-center">
                <EmptyStateIllustration className="size-[120px] mb-4" />
                <p className="text-text-4 text-[14px] font-['PingFang_SC']">
                  {localize(typeFilter !== "all" && !searchQuery.trim() ? "com_app.type_empty" : "com_app_explore_no_agents")}
                </p>
              </div>
            )}
            {agents.length === 0 && <div className="flex-1" aria-hidden />}
          </div>
        </div>
      </main>
    </div>
  );
}
