import { useCallback, useEffect, useRef, useState } from "react";
import {
    FileStatus,
    KnowledgeFile,
    KnowledgeSpace,
    SPACE_CHILDREN_DEFAULT_PAGE_SIZE,
    SortDirection,
    SortType,
    fileStatusToNumber,
    getFolderParentPathApi,
    getSpaceChildrenApi,
    searchSpaceChildrenApi,
} from "~/api/knowledge";
import { NotificationSeverity } from "~/common";
import { useToastContext } from "~/Providers";
import { SearchParams } from "../SpaceDetail/CompoundSearchInput";
import { useLocalize } from "~/hooks";
import { extractApiStatusCode } from "~/utils/apiStatusError";
import type { FolderDeletionObservation, FolderDeletionSnapshot } from "./useFolderDeletion";
import { isKnowledgeItemPending, isKnowledgeItemUnderReview } from "../knowledgeUtils";

interface UseFileManagerOptions {
    onFilesLoaded?: (spaceId: string) => void;
    onDeletionReadStarted?: () => FolderDeletionObservation;
    onDeletionSnapshot?: (snapshot: FolderDeletionSnapshot) => void;
    identityKey?: string;
    activeSpace: KnowledgeSpace | null;
    /** Optional folder ID from URL deep link — navigate here on initial load */
    initialFolderId?: string;
    /** Disable background loading/polling while the detail file list is not visible. */
    enabled?: boolean;
}

export const KNOWLEDGE_SPACE_FILES_REFRESH_EVENT = "knowledge-space-files:refresh";

type FolderReadState = "ready" | "missing" | "denied" | "failed";

async function refreshMissingPdfStatuses(
    spaceId: string,
    files: KnowledgeFile[],
    updatesById: Map<string, KnowledgeFile>,
    isCurrent: () => boolean,
) {
    const filesByParent = new Map<string | undefined, KnowledgeFile[]>();
    for (const file of files) {
        if (!file.pdfParse || !isKnowledgeItemPending(file) || updatesById.has(file.id)) continue;
        const siblings = filesByParent.get(file.parentId) ?? [];
        siblings.push(file);
        filesByParent.set(file.parentId, siblings);
    }

    for (const [parentId, siblings] of filesByParent) {
        for (let offset = 0; offset < siblings.length; offset += 100) {
            if (!isCurrent()) return;
            const batch = siblings.slice(offset, offset + 100);
            try {
                const response = await getSpaceChildrenApi({
                    space_id: spaceId,
                    parent_id: parentId,
                    file_ids: batch.map((file) => file.id),
                    page_size: batch.length,
                });
                const returned = new Map(response.data.map((file) => [file.id, file]));
                for (const file of batch) {
                    // Deleted, moved, or no longer visible here. Discard the stale estimate.
                    updatesById.set(file.id, returned.get(file.id) ?? { ...file, pdfParse: undefined });
                }
            } catch {
                // The next poll can retry this directory independently.
            }
        }
    }
}

function mergeFilesById(existing: KnowledgeFile[], incoming: KnowledgeFile[]) {
    const seenIds = new Set(existing.map((file) => String(file.id)));
    return [
        ...existing,
        ...incoming.filter((file) => {
            const id = String(file.id);
            if (seenIds.has(id)) return false;
            seenIds.add(id);
            return true;
        }),
    ];
}

export interface KnowledgeSpaceFilesRefreshEventDetail {
    spaceId?: number | string;
}

/** Dispatch the global "knowledge space files changed" event (folder create/delete/rename, etc). */
export function dispatchKnowledgeSpaceFilesRefresh(spaceId?: number | string): void {
    window.dispatchEvent(
        new CustomEvent<KnowledgeSpaceFilesRefreshEventDetail>(
            KNOWLEDGE_SPACE_FILES_REFRESH_EVENT,
            { detail: { spaceId } },
        ),
    );
}

/**
 * Manages file list state: loading, pagination, search, sorting, folder navigation.
 * Extracted from the root Knowledge component.
 */
export function useFileManager({ activeSpace, initialFolderId, enabled = true, onFilesLoaded, onDeletionSnapshot, onDeletionReadStarted, identityKey }: UseFileManagerOptions) {
    const localize = useLocalize();
    const locationRef = useRef("");
    const locationKey = `${identityKey}:${activeSpace?.id}:${initialFolderId ?? ""}`;
    locationRef.current = locationKey;
    const [folderRead, setFolderRead] = useState<{ location: string; state: FolderReadState }>();
    const folderReadState = folderRead?.location === locationKey ? folderRead.state : undefined;
    const [files, setFiles] = useState<KnowledgeFile[]>([]);
    const [currentPage, setCurrentPage] = useState(1);
    const [pageSize] = useState(SPACE_CHILDREN_DEFAULT_PAGE_SIZE);
    const [total, setTotal] = useState(0);
    // F027: cursor-based pagination for the non-search path. `nextCursor`
    // holds the token to fetch the next page; null/undefined means "no
    // further pages" (or first page). The search path keeps the legacy
    // offset+total contract because /space/{id}/search is out of F027 scope.
    const [nextCursor, setNextCursor] = useState<string | null>(null);
    const [hasMore, setHasMore] = useState(false);
    // F027 §AC-17-client-补做: track which search page has been fetched so
    // append-mode LoadMore can ask the next one. 0 = haven't fetched yet.
    const [nextSearchPage, setNextSearchPage] = useState(0);
    // Latest files snapshot for use inside polling callbacks (avoids stale closures).
    const filesRef = useRef<KnowledgeFile[]>([]);
    filesRef.current = files;
    const [loading, setLoading] = useState(false);
    const [loadError, setLoadError] = useState(false);
    const [loadMoreError, setLoadMoreError] = useState(false);
    const [searchQuery, setSearchQuery] = useState("");
    const [searchTagIds, setSearchTagIds] = useState<number[]>([]);
    const [searchScope, setSearchScope] = useState<"current" | "all">("all");
    const [statusFilter, setStatusFilter] = useState<FileStatus[]>([]);
    const [sortBy, setSortBy] = useState<SortType | undefined>(undefined);
    const [sortDirection, setSortDirection] = useState<SortDirection | undefined>(undefined);
    const [currentFolderId, setCurrentFolderId] = useState<string | undefined>(initialFolderId);
    const [currentPath, setCurrentPath] = useState<Array<{ id?: string; name: string }>>([]);

    // Optimistic-deletion ignore set. Held in a ref so loadFiles can read the
    // latest value synchronously without re-rendering. Items in this set are
    // dropped from any list fetched by the server until cleared, preventing
    // the auto-refresh poll from "reviving" a row whose delete API hasn't
    // returned yet (folders with many files can take a long time on the API).
    const pendingDeletionIdsRef = useRef<Set<string>>(new Set());

    // Serialises concurrent loadFiles calls: each call bumps this counter and
    // remembers its own id; when the response returns, it only applies state
    // if it's still the latest request. Fixes status-filter race where rapid
    // clicks let a stale response overwrite a newer one (mangled list state).
    const loadRequestIdRef = useRef(0);

    const markPendingDeletion = useCallback((ids: Array<string | number>) => {
        ids.forEach(id => pendingDeletionIdsRef.current.add(String(id)));
    }, []);

    const clearPendingDeletion = useCallback((ids: Array<string | number>) => {
        ids.forEach(id => pendingDeletionIdsRef.current.delete(String(id)));
    }, []);

    const { showToast } = useToastContext();

    // ─── Load file/folder list ──────────────────────────────────────────
    // F027 §AC-17-client-补做: page=1 replaces files (fresh load); page>1
    // appends to existing files for infinite scroll. The default path uses
    // `nextCursor` keyset; the search path keeps backend page-numbering and
    // we maintain `nextSearchPage` internally to stitch successive batches.
    const loadFiles = useCallback(
        async (page: number = 1): Promise<KnowledgeFile[]> => {
            // A deep link first installs an id-only placeholder, then /info
            // fills its role. Waiting for role prevents that transient state
            // from issuing a duplicate children request with incomplete policy.
            if (!enabled || !activeSpace?.id || !activeSpace.role) return [];

            const requestLocation = `${identityKey}:${activeSpace.id}:${currentFolderId ?? ""}`;
            if (requestLocation !== locationRef.current) return [];
            const observation = onDeletionReadStarted?.();
            const reqId = ++loadRequestIdRef.current;
            const isAppending = page > 1;
            const isSearching = searchQuery.trim().length > 0 || searchTagIds.length > 0;
            const readsCurrentFolder = Boolean(currentFolderId && (!isSearching || searchScope === "current"));
            setLoading(true);
            if (isAppending) {
                setLoadMoreError(false);
            } else {
                setLoadError(false);
                setLoadMoreError(false);
                filesRef.current = [];
                setFiles([]);
                setHasMore(false);
                setNextCursor(null);
                setNextSearchPage(0);
                setCurrentPage(1);
            }
            try {
                // No implicit status filter: the server hides other people's parse failures
                // (uploader and space managers still see them), so the client asks for
                // everything and lets that rule apply uniformly.
                const fileStatusNums = statusFilter.length > 0
                    ? statusFilter.map(fileStatusToNumber)
                    : undefined;

                // Search path: backend still page-numbered; compute next page.
                const searchPageToFetch = isSearching
                    ? (isAppending ? nextSearchPage + 1 : 1)
                    : 1;

                const res = isSearching
                    ? await searchSpaceChildrenApi({
                        space_id: activeSpace.id,
                        parent_id: searchScope === "all" ? undefined : currentFolderId,
                        page: searchPageToFetch,
                        page_size: pageSize,
                        keyword: searchQuery || undefined,
                        tag_ids: searchTagIds.length > 0 ? searchTagIds : undefined,
                        order_field: sortBy || undefined,
                        order_sort: sortDirection || undefined,
                        file_status: fileStatusNums,
                    })
                    : await getSpaceChildrenApi({
                        space_id: activeSpace.id,
                        parent_id: currentFolderId,
                        // Default path: cursor=null fetches first page; on
                        // append we send the previously returned next_cursor.
                        cursor: isAppending ? nextCursor : null,
                        page_size: pageSize,
                        order_field: sortBy || undefined,
                        order_sort: sortDirection || undefined,
                        file_status: fileStatusNums,
                    });

                // Stale-response guard: a newer loadFiles started while this
                // one was in flight (e.g. user clicked a different status
                // filter). Drop this result entirely — don't touch any state.
                if (reqId !== loadRequestIdRef.current || requestLocation !== locationRef.current) return [];

                if (readsCurrentFolder) setFolderRead({ location: requestLocation, state: "ready" });
                const incomingData = res.data;

                // Filter out rows that the user has optimistically deleted but
                // whose backend deletion has not yet returned (ghosts).
                const ignore = pendingDeletionIdsRef.current;
                const filteredData = ignore.size > 0
                    ? incomingData.filter(f => !ignore.has(String(f.id)))
                    : incomingData;
                const previous = isAppending ? filesRef.current : [];
                const nextFiles = isAppending ? mergeFilesById(previous, filteredData) : filteredData;
                onDeletionSnapshot?.({ observation, spaceId: activeSpace.id, folderId: currentFolderId, files: nextFiles, projectedFiles: res.data, scopeDeletionStatus: res.scopeDeletionStatus });
                onFilesLoaded?.(activeSpace.id);
                const uniqueAddedCount = nextFiles.length - previous.length;
                const responseHasMore = Boolean((res as any).has_more);
                const responseNextCursor = (res as any).next_cursor ?? null;
                const invalidCursor = !isSearching && responseHasMore && !responseNextCursor;
                const invalidEmptyPage = responseHasMore && filteredData.length === 0;
                const invalidDuplicatePage = isAppending && responseHasMore && uniqueAddedCount === 0;

                filesRef.current = nextFiles;
                setFiles(nextFiles);

                if (invalidCursor || invalidEmptyPage || invalidDuplicatePage) {
                    if (nextFiles.length === 0) setLoadError(true);
                    else setLoadMoreError(true);
                    setHasMore(false);
                    return nextFiles;
                }

                // Update pagination tokens per envelope shape.
                if (isSearching) {
                    // F040: search now returns `has_more` directly (batch-scan, no
                    // exact total) — drive next-page off it instead of total math.
                    setHasMore(responseHasMore);
                    setNextSearchPage(searchPageToFetch);
                } else {
                    setNextCursor(responseNextCursor);
                    setHasMore(responseHasMore);
                    if (!isAppending) setNextSearchPage(0); // reset on fresh default-path load
                }

                setCurrentPage(page);
                return nextFiles;
            } catch (error) {
                if (reqId === loadRequestIdRef.current && requestLocation === locationRef.current) {
                    if (readsCurrentFolder) {
                        const code = extractApiStatusCode(error);
                        const state = code === 18010 ? "missing" : code === 18040 ? "denied" : "failed";
                        if (!isAppending || state !== "failed") {
                            setFolderRead({ location: requestLocation, state });
                        }
                        if (state !== "failed") {
                            filesRef.current = [];
                            setFiles([]);
                            setHasMore(false);
                            return [];
                        }
                    }
                    console.error("Failed to load knowledge space files:", error);
                    if (isAppending) {
                        setLoadMoreError(true);
                    } else {
                        setFiles([]);
                        setLoadError(true);
                    }
                    setHasMore(false);
                    showToast({ message: localize("com_knowledge.load_file_list_failed"), severity: NotificationSeverity.WARNING });
                }
                return [];
            } finally {
                // Only the latest request clears the loading flag, otherwise a
                // stale response would hide the spinner of the in-flight one.
                if (reqId === loadRequestIdRef.current) setLoading(false);
            }
        },
        [onDeletionReadStarted, onDeletionSnapshot, identityKey, onFilesLoaded, enabled, activeSpace?.id, activeSpace?.role, searchQuery, searchTagIds, searchScope, statusFilter, sortBy, sortDirection, currentFolderId, pageSize, nextCursor, nextSearchPage, showToast, localize]
    );

    // Derive total from accumulated files + has_more for UI progress badges.
    // Replaces the old per-batch setTotal in loadFiles; setTotal is still
    // exposed for optimistic deletion adjustments by callers.
    useEffect(() => {
        setTotal(files.length + (hasMore ? 1 : 0));
    }, [files.length, hasMore]);

    // Bumped on space switch to guarantee the filter effect fires even when
    // search state was already empty (no dep change otherwise).
    const [reloadToken, setReloadToken] = useState(0);
    const isActiveSpaceReady = Boolean(enabled && activeSpace?.id && activeSpace.role);

    // Initialize when space information becomes ready or the location changes.
    // Enriching an already-ready space's role must not clear and reload its files.
    useEffect(() => {
        if (isActiveSpaceReady && activeSpace) {
            setCurrentPage(1);
            setSearchQuery("");
            setSearchTagIds([]);
            setStatusFilter([]);
            // Clear the previous space/folder's rows so the detail pane shows its
            // loading state (gated on `loading && files.length === 0`) on every
            // switch — not just for empty (e.g. department) spaces — instead of
            // lingering on stale files until the new list arrives.
            setFiles([]);

            // The URL folder id is the single source of truth — sync the content
            // pane to it on every change. A previous "consumed" guard skipped
            // re-entering an already-visited folder (its id was still marked
            // consumed), which left the URL on /folder/<id> while the pane reset
            // to the space root — folders became un-enterable from the sidebar tree.
            if (initialFolderId) {
                setCurrentFolderId(initialFolderId);
                // Fetch the breadcrumb path for the URL folder. The API now
                // includes the folder itself as the leaf (with its real name),
                // so we use it directly — no extra children lookup, and no
                // intermittent fall-back to the raw id.
                const requestLocation = locationRef.current;
                getFolderParentPathApi(activeSpace.id, initialFolderId)
                    .then((parentPath) => {
                        if (locationRef.current !== requestLocation) return;
                        setCurrentPath(parentPath);
                    })
                    .catch(() => {
                        if (locationRef.current !== requestLocation) return;
                        setCurrentPath([{ id: initialFolderId, name: initialFolderId }]);
                    });
                // Don't call loadFiles here — the currentFolderId change watcher effect will trigger it
            } else {
                setCurrentFolderId(undefined);
                setCurrentPath([]);
            }
            // Space readiness, id, and deep-link folder changes all flow
            // through this single trigger. The loader effect intentionally does
            // not depend on those values directly, avoiding an immediate fetch
            // plus a second fetch after the reset state is committed.
            setReloadToken(t => t + 1);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps -- role availability is represented by readiness; role enrichment must not reset files
    }, [isActiveSpaceReady, activeSpace?.id, initialFolderId, identityKey]);

    // Reload files when folder navigation, filters, or space (via reloadToken) change.
    // All state updates from the space effect are batched by React, so when this effect
    // runs on the re-render, searchQuery/searchTagIds are already cleared.
    useEffect(() => {
        if (reloadToken > 0 && isActiveSpaceReady) {
            setCurrentPage(1);
            loadFiles(1);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps -- readiness/location changes are funneled through reloadToken
    }, [searchQuery, searchTagIds, searchScope, statusFilter, sortBy, sortDirection, currentFolderId, reloadToken]);

    // ─── Auto-polling for pending files ─────────────────────────────────
    // F027 §AC-17-client-补做: in infinite-scroll mode we cannot re-fetch
    // "the current page" — that concept is gone. Instead the 5s poll now
    // refreshes only the status/progress fields of already-loaded rows
    // without touching the cursor chain. Rows newly returned by the API
    // that we haven't seen (e.g. just-uploaded) get prepended to the head.
    // Search results keep their membership and order. Only active PDF status is refreshed by ID.
    const loadFilesRef = useRef(loadFiles);
    const statusPollInFlight = useRef(false);
    loadFilesRef.current = loadFiles;

    const refreshLoadedStatuses = useCallback(async () => {
        if (!enabled || !activeSpace?.id) return;
        const currentFiles = filesRef.current;
        if (currentFiles.length === 0) return;
        if (currentFiles.some((file) => file.recycleStatus === "deleting")) {
            // A completed recycle operation removes the row from normal listings.
            // The status-only merge keeps absent rows, so reload the list instead.
            await loadFilesRef.current(1);
            return;
        }
        const isSearching = searchQuery.trim().length > 0 || searchTagIds.length > 0;
        const requestLocation = locationRef.current;
        const requestId = loadRequestIdRef.current;
        const isCurrent = () => requestLocation === locationRef.current && requestId === loadRequestIdRef.current;
        const observation = isSearching ? undefined : onDeletionReadStarted?.();

        try {
            const fileStatusNums = statusFilter.length > 0
                ? statusFilter.map(fileStatusToNumber)
                : undefined;
            // Cap the poll fetch at 100 to bound the request — pending files
            // (recent update_time) sit at the top under default sort anyway.
            const fetchSize = Math.min(currentFiles.length, 100);
            const res = isSearching ? undefined : await getSpaceChildrenApi({
                space_id: activeSpace.id,
                parent_id: currentFolderId,
                cursor: null,
                page_size: fetchSize,
                order_field: sortBy || undefined,
                order_sort: sortDirection || undefined,
                file_status: fileStatusNums,
            });

            if (!isCurrent()) return;
            const newFiles = res?.data ?? [];
            const updatesById = new Map(newFiles.map((file) => [file.id, file]));
            // Exact IDs also refresh off-page rows and rows that have left the selected status filter.
            await refreshMissingPdfStatuses(activeSpace.id, currentFiles, updatesById, isCurrent);
            if (!isCurrent() || (isSearching && updatesById.size === 0)) return;
            if (res) {
                const observedFiles = mergeFilesById(newFiles, filesRef.current).map(file => updatesById.get(file.id) ?? file);
                onDeletionSnapshot?.({ observation, spaceId: activeSpace.id, folderId: currentFolderId, files: observedFiles, projectedFiles: newFiles, scopeDeletionStatus: res.scopeDeletionStatus });
            }

            setFiles(prev => {
                const knownIds = new Set(prev.map(f => String(f.id)));
                // Replace matched rows wholesale — the API returns the full
                // refreshed row; nextCursor / accumulated tail untouched.
                const merged = prev.map(f => updatesById.get(String(f.id)) ?? f);
                // Prepend rows we haven't seen (likely user-uploaded since
                // last load). Filter pending-deletion ghosts here too.
                const ignore = pendingDeletionIdsRef.current;
                const newRows = newFiles.filter(f =>
                    !knownIds.has(String(f.id)) && !ignore.has(String(f.id))
                );
                return newRows.length > 0 ? [...newRows, ...merged] : merged;
            });
        } catch {
            // Silent — polling failure must not toast.
        }
    }, [onDeletionReadStarted, onDeletionSnapshot, enabled, activeSpace?.id, searchQuery, searchTagIds, statusFilter, sortBy, sortDirection, currentFolderId]);

    const refreshLoadedStatusesRef = useRef(refreshLoadedStatuses);
    refreshLoadedStatusesRef.current = refreshLoadedStatuses;

    useEffect(() => {
        if (!enabled || !activeSpace?.id || typeof window === "undefined") return;
        const handleKnowledgeSpaceFilesRefresh = (event: Event) => {
            const detail = (event as CustomEvent<KnowledgeSpaceFilesRefreshEventDetail>).detail;
            if (!detail?.spaceId) return;
            if (String(detail.spaceId) !== String(activeSpace.id)) return;
            // Structural change (folder create/delete/rename) — reset to first
            // page; the accumulated tail is no longer trustworthy.
            loadFilesRef.current(1);
        };
        window.addEventListener(KNOWLEDGE_SPACE_FILES_REFRESH_EVENT, handleKnowledgeSpaceFilesRefresh);
        return () => {
            window.removeEventListener(KNOWLEDGE_SPACE_FILES_REFRESH_EVENT, handleKnowledgeSpaceFilesRefresh);
        };
    }, [enabled, activeSpace?.id]);

    useEffect(() => {
        if (!enabled) return;
        // Poll while the list contains any row that could still change without
        // user action: processing/uploading rows (isKnowledgeItemPending) OR
        // rows locked by a pending file-change approval — rename / delete /
        // move — whose decision arrives out of band (isKnowledgeItemUnderReview
        // covers fileChangeApproval.status === "pending"). Without the second
        // predicate, an approved rename/delete keeps the "待审核" badge until
        // the user manually reloads.
        const hasPending = files.some(
            (f) => isKnowledgeItemPending(f) || isKnowledgeItemUnderReview(f) || f.recycleStatus === "deleting"
        );
        if (!hasPending) return;

        const timer = setInterval(() => {
            if (statusPollInFlight.current) return;
            statusPollInFlight.current = true;
            void refreshLoadedStatusesRef.current().finally(() => { statusPollInFlight.current = false; });
        }, 5000);

        return () => clearInterval(timer);
    }, [enabled, files]);

    // ─── Search handler ─────────────────────────────────────────────────
    const handleSearch = useCallback((params: SearchParams) => {
        setSearchQuery(params.keyword);
        setSearchTagIds(params.tagIds);
        setSearchScope(params.scope);
    }, []);

    // ─── Sort handler ───────────────────────────────────────────────────
    const handleSort = useCallback((newSortBy: SortType, newDirection: SortDirection) => {
        setSortBy(newSortBy);
        setSortDirection(newDirection);
    }, []);

    // ─── Pagination ─────────────────────────────────────────────────────
    const handlePageChange = useCallback(
        (page: number) => {
            loadFiles(page);
        },
        [loadFiles]
    );

    const loadMore = useCallback(() => {
        if (loading || !hasMore || loadMoreError) return;
        loadFiles(currentPage + 1);
    }, [currentPage, hasMore, loadFiles, loadMoreError, loading]);

    // ─── Folder navigation ───────────────────────────────────────────────
    const handleNavigateFolder = useCallback(
        async (folderId?: string) => {
            if (!folderId || !activeSpace) {
                // Navigate back to root
                setCurrentFolderId(undefined);
                setCurrentPath([]);
                return;
            }

            setCurrentFolderId(folderId);

            // Check if clicking a breadcrumb item already in the path
            const existingIdx = currentPath.findIndex(p => p.id === folderId);
            if (existingIdx >= 0) {
                setCurrentPath(prev => prev.slice(0, existingIdx + 1));
                return;
            }

            // Fetch the full breadcrumb path from API. It now includes the
            // target folder itself as the leaf (with its authoritative name),
            // so we use it directly instead of guessing the leaf name from the
            // local file list (which is often stale right after navigating in
            // from the sidebar tree, and used to fall back to the raw id).
            try {
                const parentPath = await getFolderParentPathApi(activeSpace.id, folderId);
                setCurrentPath(parentPath);
            } catch {
                // API failed: best-effort leaf from the local list, else the id.
                const folder = files.find(f => f.id === folderId);
                setCurrentPath(prev => [...prev, { id: folderId, name: folder?.name || folderId }]);
            }
        },
        [activeSpace, currentPath, files]
    );

    return {
        files,
        setFiles,
        currentPage,
        pageSize,
        total,
        setTotal,
        // F027: cursor-based progress hints — the SpaceDetail page consumes
        // `hasMore` to decide whether to render the infinite-scroll loader.
        nextCursor,
        hasMore,
        loading: loading || Boolean(enabled && activeSpace?.role && initialFolderId && !folderReadState),
        folderReadState,
        loadError,
        loadMoreError,
        searchQuery,
        searchTagIds,
        searchScope,
        statusFilter,
        setStatusFilter,
        sortBy,
        sortDirection,
        currentFolderId,
        currentPath,
        loadFiles,
        loadMore,
        handleSearch,
        handleSort,
        handlePageChange,
        handleNavigateFolder,
        markPendingDeletion,
        clearPendingDeletion,
    };
}
