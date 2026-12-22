import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useRecoilState, useRecoilValue } from "recoil";
import { NotificationSeverity } from "~/common";
import type { AppItem } from "~/@types/app";
import { getFrequently, pinAppApi, recordUsedAppApi } from "~/api/apps";
import { useToastContext } from "~/Providers";
import { useLocalize } from "~/hooks";
import { type AppTypeFilter, flowTypeForFilter } from "~/pages/apps/appTypes";
import { getAppShareUrl, hasAppShareEntry } from "~/pages/apps/appUtils";
import {
  appSearchQueryState,
  filteredAppsSelector,
  recentAppsState,
} from "~/pages/apps/store/appCenterAtoms";
import {
  normalizeAppChatReturn,
  writeAppChatOrigin,
  writeAppChatReturnTo,
} from "~/pages/appChat/appChatOrigin";
import { isDemoId } from "~/mock/demo/ids";
import { copyText, generateUUID } from "~/utils";

const APP_CENTER_PAGE_SIZE = 20;

function mergeAppsById(existing: AppItem[], incoming: AppItem[]) {
  const seenIds = new Set(existing.map((app) => String(app.id)));
  return [
    ...existing,
    ...incoming.filter((app) => {
      const id = String(app.id);
      if (seenIds.has(id)) return false;
      seenIds.add(id);
      return true;
    }),
  ];
}

/**
 * Hook for the App Center home page.
 * Handles: fetching apps, search, pin toggle, continue/start chat, share.
 */
export function useAppCenter() {
  const navigate = useNavigate();
  const location = useLocation();
  const { showToast } = useToastContext();
  const localize = useLocalize();
  const appFlowOriginKey = (flowId: string) => `app-flow-origin:${flowId}`;
  /** DEV sample rows (~/mock/demo) exist only in the list response: say so instead of acting. */
  const blockDemoApp = useCallback(
    (app: AppItem) => {
      if (!isDemoId(app.id)) return false;
      showToast?.({ message: localize("com_demo_data.readonly_toast"), severity: NotificationSeverity.INFO });
      return true;
    },
    [localize, showToast],
  );
  const appLastOriginKey = "app-last-origin";

  const [, setRecentApps] = useRecoilState(recentAppsState);
  const [searchQuery, setSearchQuery] = useRecoilState(appSearchQueryState);
  const searchedApps = useRecoilValue(filteredAppsSelector);

  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [page, setPage] = useState(1);
  const appsRef = useRef<AppItem[]>([]);
  const requestSeqRef = useRef(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      // An old tab must not overwrite the shared list after the user switches back.
      mountedRef.current = false;
      requestSeqRef.current += 1;
    };
  }, []);
  // Kind filter (F001). A ref feeds fetchApps so switching kinds does not rebuild it.
  const [typeFilter, setTypeFilterState] = useState<AppTypeFilter>("all");
  const typeFilterRef = useRef<AppTypeFilter>("all");

  // Rows for the current kind. The server owns the kind filter, so this is a
  // no-op once its page has arrived — it only covers the frames between a tab
  // switch and its response: the previous kind's rows drop immediately, while
  // rows that also belong to the new kind stay put, so the grid's layout
  // animation can glide them to their new slots (the knowledge home's category
  // switch, where the filter is client-side too).
  const apps = useMemo(() => {
    const flowType = flowTypeForFilter(typeFilter);
    return flowType === undefined ? searchedApps : searchedApps.filter((item) => Number(item.flow_type) === flowType);
  }, [searchedApps, typeFilter]);

  /** Fetch apps with recent history */
  const fetchApps = useCallback(
    async (nextPage: number = 1, isAppend: boolean = false) => {
      if (!mountedRef.current) return;
      const requestId = ++requestSeqRef.current;
      if (isAppend) {
        setLoadingMore(true);
        setLoadMoreError(false);
      } else {
        setLoading(true);
        setLoadingMore(false);
        setLoadError(false);
        setLoadMoreError(false);
      }

      try {
        const res: unknown = await getFrequently(nextPage, APP_CENTER_PAGE_SIZE, flowTypeForFilter(typeFilterRef.current));
        if (requestId !== requestSeqRef.current) return;

        const payload = ((res as { data?: { list?: AppItem[]; total?: number } })?.data ?? {}) as {
          list?: AppItem[];
          total?: number;
        };
        const list = Array.isArray(payload.list) ? payload.list : [];
        const total = Number(payload.total ?? 0);
        const previous = isAppend ? appsRef.current : [];
        const nextApps = isAppend ? mergeAppsById(previous, list) : list;
        const uniqueAddedCount = nextApps.length - previous.length;

        if (nextApps.length < total && (list.length === 0 || (isAppend && uniqueAddedCount === 0))) {
          if (isAppend) setLoadMoreError(true);
          else {
            appsRef.current = [];
            setRecentApps([]);
            setLoadError(true);
          }
          setHasMore(false);
          return;
        }

        appsRef.current = nextApps;
        setRecentApps(nextApps);
        setPage(nextPage);
        setHasMore(nextApps.length < total);
      } catch (error) {
        if (requestId !== requestSeqRef.current) return;
        console.error("Failed to load app center list:", error);
        if (isAppend) {
          setLoadMoreError(true);
        } else {
          appsRef.current = [];
          setRecentApps([]);
          setLoadError(true);
        }
        setHasMore(false);
      } finally {
        if (requestId === requestSeqRef.current) {
          if (isAppend) setLoadingMore(false);
          else setLoading(false);
        }
      }
    },
    [setRecentApps],
  );

  /** Show one kind of app; the list pages on the server, so the kind goes to the request. */
  const setTypeFilter = useCallback(
    (next: AppTypeFilter) => {
      if (next === typeFilterRef.current) return;
      typeFilterRef.current = next;
      setTypeFilterState(next);
      fetchApps(1, false);
    },
    [fetchApps],
  );

  /** A keyword typed from an empty box searches every kind, as the knowledge home tabs do. */
  const handleSearchChange = useCallback(
    (value: string) => {
      if (!searchQuery.trim() && value.trim()) setTypeFilter("all");
      setSearchQuery(value);
    },
    [searchQuery, setSearchQuery, setTypeFilter],
  );

  const loadMore = useCallback(() => {
    if (loading || loadingMore || loadMoreError || !hasMore) return;
    fetchApps(page + 1, true);
  }, [fetchApps, hasMore, loadMoreError, loading, loadingMore, page]);

  /** Toggle pin state for an app */
  const togglePin = useCallback(
    async (app: AppItem) => {
      if (blockDemoApp(app)) return;
      const shouldPin = !app.is_pinned;
      try {
        const response = await pinAppApi(app.id, shouldPin);
        if (response?.status_code !== 200) {
          throw new Error("App pin request failed");
        }
        // Refresh the list to get updated pin state from backend
        await fetchApps();
      } catch {
        showToast?.({
          message: shouldPin ? localize("com_app_pin_failed") : localize("com_app_unpin_failed"),
          severity: NotificationSeverity.WARNING,
        });
      }
    },
    [blockDemoApp, fetchApps, localize, showToast],
  );

  /** Navigate into an app — always create a new conversation */
  const continueChat = useCallback(
    (app: AppItem) => {
      if (blockDemoApp(app)) return;
      // Hosted applications (flow_type 35) are web surfaces, not conversations:
      // they must open `/apps/{slug}` (served outside this SPA), not the chat route
      // they have none of. Open in a NEW tab so the app center stays put — a
      // same-tab navigation left no way back — and re-record the open so they stay
      // near the top. Open FIRST, synchronously in the click gesture, or the popup
      // is blocked; the record is then fire-and-forget (this tab does not navigate).
      // `noopener`: the app may run arbitrary code and must not reach this tab.
      if (app.flow_type === 35 && app.slug) {
        window.open(`/apps/${app.slug}`, "_blank", "noopener");
        recordUsedAppApi(String(app.id)).catch(() => {});
        return;
      }
      const chatId = generateUUID(32);
      const returnTo = normalizeAppChatReturn(location.pathname) ?? "/apps";
      writeAppChatOrigin(chatId, "center");
      if (returnTo === "/apps") writeAppChatReturnTo(chatId, returnTo);
      try {
        sessionStorage.setItem(appFlowOriginKey(String(app.id)), "center");
        sessionStorage.setItem(appLastOriginKey, "center");
      } catch {
        // ignore storage failures
      }
      navigate(
        `/app/${chatId}/${app.id}/${app.flow_type}?from=center&returnTo=${encodeURIComponent(returnTo)}`,
        {
          state: { appSurfaceReturn: returnTo },
        },
      );
    },
    [blockDemoApp, location.pathname, navigate],
  );

  /** Create a new conversation and navigate */
  const startChat = useCallback(
    (app: AppItem) => {
      if (blockDemoApp(app)) return;
      const chatId = generateUUID(32);
      const returnTo = normalizeAppChatReturn(location.pathname) ?? "/apps";
      writeAppChatOrigin(chatId, "center");
      if (returnTo === "/apps") writeAppChatReturnTo(chatId, returnTo);
      try {
        sessionStorage.setItem(appFlowOriginKey(String(app.id)), "center");
        sessionStorage.setItem(appLastOriginKey, "center");
      } catch {
        // ignore storage failures
      }
      navigate(
        `/app/${chatId}/${app.id}/${app.flow_type}?from=center&returnTo=${encodeURIComponent(returnTo)}`,
        {
          state: { appSurfaceReturn: returnTo },
        },
      );
    },
    [blockDemoApp, location.pathname, navigate],
  );

  /** Copy share link to clipboard */
  const shareApp = useCallback(
    async (app: AppItem) => {
      if (app.can_share !== true || !hasAppShareEntry(app)) return;
      const url = getAppShareUrl(app.id, app.flow_type, app.slug);
      try {
        await copyText(url);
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
    },
    [localize, showToast],
  );

  return {
    apps,
    loading,
    refreshing: loading && appsRef.current.length > 0 && apps.length > 0,
    loadingMore,
    loadError,
    loadMoreError,
    hasMore,
    searchQuery,
    setSearchQuery: handleSearchChange,
    typeFilter,
    setTypeFilter,
    fetchApps,
    loadMore,
    togglePin,
    continueChat,
    startChat,
    shareApp,
  };
}
