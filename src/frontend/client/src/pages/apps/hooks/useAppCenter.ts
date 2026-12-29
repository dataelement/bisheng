import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { useRecoilState, useRecoilValue } from "recoil";
import { NotificationSeverity } from "~/common";
import type { AppItem } from "~/@types/app";
import { getFrequently, pinAppApi, recordUsedAppApi } from "~/api/apps";
import { useToastContext } from "~/Providers";
import { useLocalize } from "~/hooks";
import { type AppTypeFilter, flowTypeForFilter } from "~/pages/apps/appTypes";
import { getAppShareUrl } from "~/pages/apps/appUtils";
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

function movePin(rows: AppItem[], id: string, pinned: boolean) {
  const index = rows.findIndex((item) => item.id === id);
  if (index < 0) return rows;
  const next = rows.slice();
  const [item] = next.splice(index, 1);
  const updated = { ...item, is_pinned: pinned };
  if (pinned) {
    next.unshift(updated);
  } else {
    const used = Date.parse(item.last_used_time ?? "") || 0;
    const before = next.findIndex((row) =>
      !row.is_pinned && (Date.parse(row.last_used_time ?? "") || 0) < used,
    );
    next.splice(before < 0 ? next.length : before, 0, updated);
  }
  return next;
}

async function readApps(page: number, limit: number, filter: AppTypeFilter) {
  const res = await getFrequently(page, limit, flowTypeForFilter(filter)) as {
    status_code?: number;
    data?: { list: AppItem[]; total: number };
  };
  if ((res?.status_code != null && res.status_code !== 200) || !Array.isArray(res?.data?.list)) {
    throw new Error("Invalid recent apps response");
  }
  return res.data;
}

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
  const apps = useRecoilValue(filteredAppsSelector);

  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [page, setPage] = useState(1);
  const [syncVersion, setSyncVersion] = useState(0);
  const latestSync = useRef(0);
  const appsRef = useRef<AppItem[]>([]);
  const pendingPins = useRef(new Map<string, {
    pinned: boolean;
    flowType: number;
    request: ReturnType<typeof pinAppApi>;
  }>());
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

  const requestSync = useCallback(() => {
    // Invalidate older reads immediately, before React runs the next effect cleanup.
    latestSync.current += 1;
    setSyncVersion(latestSync.current);
  }, []);

  // Keep the confirmed list intact so a failed save only rolls back its own card.
  const publishApps = useCallback(() => {
    let rows = appsRef.current;
    for (const [id, change] of pendingPins.current) {
      rows = movePin(rows, id, change.pinned);
    }
    setRecentApps(rows);
  }, [setRecentApps]);

  // Refresh the loaded prefix in one consistent order without replacing the grid with a spinner.
  useEffect(() => {
    if (!syncVersion || loading || loadingMore) return;
    let active = true;
    const requestId = requestSeqRef.current;
    const isCurrent = () => active && requestId === requestSeqRef.current && syncVersion === latestSync.current;
    const limit = page * APP_CENTER_PAGE_SIZE;
    void readApps(1, limit, typeFilter)
      .then(({ list, total }) => {
        if (!isCurrent() || list.length < Math.min(limit, total)) return;
        appsRef.current = list;
        publishApps();
        setHasMore(list.length < total);
        setLoadMoreError(false);
      })
      .catch(() => {
        // A failed read does not undo a confirmed write. Keep the current cards.
      })
      .finally(() => {
        if (isCurrent()) setSyncVersion(0);
      });
    return () => { active = false; };
  }, [syncVersion, loading, loadingMore, page, typeFilter, publishApps]);

  /** Fetch apps with recent history */
  const fetchApps = useCallback(
    async (nextPage: number = 1, isAppend: boolean = false) => {
      if (!mountedRef.current) return;
      const requestId = ++requestSeqRef.current;
      if (isAppend) {
        setLoadingMore(true);
        setLoadMoreError(false);
      } else {
        setSyncVersion(0);
        setLoading(true);
        setLoadingMore(false);
        setLoadError(false);
        setLoadMoreError(false);
        appsRef.current = [];
        setRecentApps([]);
      }

      try {
        const filter = typeFilterRef.current;
        if (!isAppend && pendingPins.current.size) {
          // A newly selected kind should read the saved order once, even during a pin.
          const kind = flowTypeForFilter(filter);
          const saves = [...pendingPins.current.values()].filter((p) => kind == null || p.flowType === kind);
          await Promise.allSettled(saves.map((p) => p.request));
          if (requestId !== requestSeqRef.current) return;
        }
        const { list, total } = await readApps(nextPage, APP_CENTER_PAGE_SIZE, filter);
        if (requestId !== requestSeqRef.current) return;
        const previous = isAppend ? appsRef.current : [];
        const nextApps = isAppend ? mergeAppsById(previous, list) : list;
        const uniqueAddedCount = nextApps.length - previous.length;

        if (nextApps.length < total && (list.length === 0 || (isAppend && uniqueAddedCount === 0))) {
          if (isAppend) setLoadMoreError(true);
          else setLoadError(true);
          setHasMore(false);
          return;
        }

        appsRef.current = nextApps;
        publishApps();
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
    [publishApps, setRecentApps],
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

  const loadMore = useCallback(() => {
    if (loading || loadingMore || loadMoreError || !hasMore) return;
    fetchApps(page + 1, true);
  }, [fetchApps, hasMore, loadMoreError, loading, loadingMore, page]);

  /** Toggle pin state for an app */
  const togglePin = useCallback(
    async (app: AppItem) => {
      if (blockDemoApp(app) || pendingPins.current.has(app.id)) return;
      const shouldPin = !app.is_pinned;
      try {
        const request = pinAppApi(app.id, shouldPin);
        pendingPins.current.set(app.id, { pinned: shouldPin, flowType: app.flow_type, request });
        publishApps();
        const response = await request;
        if (response?.status_code !== 200) {
          throw new Error("App pin request failed");
        }
        // A category switch clears the base list and waits for relevant writes before reading it.
        if (!mountedRef.current || !appsRef.current.some((row) => row.id === app.id)) return;
        appsRef.current = movePin(appsRef.current, app.id, shouldPin);
        requestSync();
      } catch {
        if (!mountedRef.current) return;
        showToast?.({
          message: shouldPin ? localize("com_app_pin_failed") : localize("com_app_unpin_failed"),
          severity: NotificationSeverity.WARNING,
        });
      } finally {
        pendingPins.current.delete(app.id);
        if (mountedRef.current) publishApps();
      }
    },
    [blockDemoApp, localize, publishApps, requestSync, showToast],
  );

  /** Navigate into an app — always create a new conversation */
  const continueChat = useCallback(
    (app: AppItem) => {
      if (blockDemoApp(app)) return;
      // Hosted applications (flow_type 35) are web surfaces, not conversations:
      // they must open `/apps/{slug}` (served outside this SPA), not the chat route
      // they have none of. Open in a NEW tab so the app center stays put — a
      // same-tab navigation left no way back — and re-record the open so they stay
      // near the top. Open synchronously in the click gesture to avoid popup blocking.
      // `noopener`: the app may run arbitrary code and must not reach this tab.
      if (app.flow_type === 35 && app.slug) {
        window.open(`/apps/${app.slug}`, "_blank", "noopener");
        // The center stays mounted. Refresh only after the server has recorded the open.
        void recordUsedAppApi(String(app.id))
          .then((response) => {
            const kind = flowTypeForFilter(typeFilterRef.current);
            if (response?.status_code === 200 && mountedRef.current && (kind == null || kind === app.flow_type)) {
              requestSync();
            }
          })
          .catch(() => {});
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
    [blockDemoApp, location.pathname, navigate, requestSync],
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
      if (app.can_share !== true) return;
      const url = getAppShareUrl(app.id, app.flow_type);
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
    startChat,
    shareApp,
  };
}
