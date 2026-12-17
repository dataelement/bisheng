import { useSubjectSearch } from "../selectComponent/useSubjectSearch"
import {
  getDepartmentChildrenApi,
  getDepartmentPathTreeApi,
  searchDepartmentsApi,
} from "@/controllers/API/department"
import { managementRequestScope } from "@/controllers/managementScope"
import { showApiError } from "@/controllers/request"
import { DepartmentSearchResult, DepartmentTreeNode } from "@/types/api/department"
import { useCallback, useEffect, useRef, useState, type InputHTMLAttributes } from "react"
import { isCancelledError, useQueryClient } from "@tanstack/react-query"

/**
 * F038: per-layer lazy department tree (browse / server search / locate), shared
 * by the platform nav tree and every "pick a department" entry. Browse keeps a
 * normalized lazy model (a node map + per-parent child ids loaded on demand);
 * search and locate render the backend's pruned tree directly. Permission scope
 * is decided by the backend — this hook is scope-agnostic.
 */

/** childIds map key for the root layer (real department ids are >= 1). */
const ROOT_KEY = -1

export interface UseLazyDepartmentTreeOptions {
  /** Show archived nodes (management nav tree only; pickers leave false). */
  includeArchived?: boolean
  /** Fetch the root layer on mount (default true). */
  autoLoad?: boolean
  /** After the root layer loads, also expand each root once (mirrors the old nav
   *  tree's "first level expanded"). Default false. */
  autoExpandRoots?: boolean
  /** Hide a materialized-path subtree (browse + search). Used by the "move
   *  department" picker to forbid selecting the moving dept or its descendants
   *  as the new parent (path prefix = the moving dept's own path). */
  excludeSubtreePath?: string
  // Data source (default: the platform department APIs). The authorization pickers
  // pass the grant-subject endpoints — same node shape, different (auth) scope.
  // Provide all three together; pass them memoized (stable identity) to avoid
  // re-fetch churn. ``cacheKey`` namespaces the react-query cache per source.
  fetchChildren?: (parentId: number | null) => Promise<DepartmentTreeNode[]>
  fetchSearch?: (keyword: string) => Promise<DepartmentSearchResult>
  fetchPathTree?: (deptInternalId: number) => Promise<DepartmentSearchResult>
  cacheKey?: string
}

export interface LazyDepartmentTree {
  rootIds: number[]
  getNode: (id: number) => DepartmentTreeNode | undefined
  getChildIds: (id: number) => number[] | undefined
  expanded: Set<number>
  loadingIds: Set<number>
  initialLoading: boolean
  hasLayerError: (parentId: number | null) => boolean
  retryLayer: (parentId: number | null) => void
  /** Expand/collapse a node, loading its child layer on first expand. */
  toggle: (node: DepartmentTreeNode) => void
  /** Invalidate + refetch one layer after a create/move/archive (AC-05). Pass
   *  null for the root layer. */
  reloadLayer: (parentId: number | null) => Promise<void>
  /** Invalidate + refetch every currently-loaded layer (root + expanded), keeping
   *  expand state. Use after a mutation whose affected parents aren't all known
   *  (e.g. a move refreshes both old and new parent if both are loaded). */
  refreshAll: () => Promise<void>
  // search
  keyword: string
  setKeyword: (kw: string) => void
  searchMode: boolean
  searchRoots: DepartmentTreeNode[]
  searching: boolean
  searchFailed: boolean
  searchTooLong: boolean
  retrySearch: () => void
  searchInputProps: Omit<InputHTMLAttributes<HTMLInputElement>, "size" | "prefix">
  truncated: boolean
  matchedIds: Set<number>
  // locate / echo a deep value
  reveal: (deptInternalId: number, options?: { refresh?: boolean }) => Promise<number[]>
}

function collectMatched(roots: DepartmentTreeNode[], out: Set<number>) {
  for (const n of roots) {
    if (n.matched) out.add(n.id)
    if (n.children?.length) collectMatched(n.children, out)
  }
}

/** Recursively drop nodes inside an excluded materialized-path subtree. */
function pruneExcluded(nodes: DepartmentTreeNode[], excludePath?: string): DepartmentTreeNode[] {
  if (!excludePath) return nodes
  return nodes
    .filter((n) => !(n.path && n.path.startsWith(excludePath)))
    .map((n) => (n.children?.length ? { ...n, children: pruneExcluded(n.children, excludePath) } : n))
}

/** Follow a single-path pruned tree (locate response) down to its leaf, collecting
 *  the ancestor→target id chain. */
function chainOf(roots: DepartmentTreeNode[]): number[] {
  const ids: number[] = []
  let cur: DepartmentTreeNode | undefined = roots[0]
  while (cur) {
    ids.push(cur.id)
    cur = cur.children?.[0]
  }
  return ids
}

export function departmentTreeCacheKey(includeArchived: boolean, tenant = managementRequestScope()) {
  return `dept:${includeArchived}:${tenant ?? "home"}`
}

export function useLazyDepartmentTree(
  options: UseLazyDepartmentTreeOptions = {}
): LazyDepartmentTree {
  const { includeArchived = false, autoLoad = true, autoExpandRoots = false, excludeSubtreePath } = options
  const queryClient = useQueryClient()
  const [managementTenant, setManagementTenant] = useState<number | null>(() => managementRequestScope())
  useEffect(() => {
    const syncTenant = () => setManagementTenant(managementRequestScope())
    window.addEventListener("bisheng:management-scope-changed", syncTenant)
    return () => window.removeEventListener("bisheng:management-scope-changed", syncTenant)
  }, [])
  // The department APIs follow the selected management view. A shared cache key
  // would keep showing the previous tenant's departments after switching to Root.
  const cacheKey = options.cacheKey ?? departmentTreeCacheKey(includeArchived, managementTenant)

  // Effective data source, kept in a ref so the fetch callbacks stay stable even
  // if the caller passes inline (non-memoized) fetchers. Defaults to the platform
  // department APIs; the authorization pickers inject the grant-subject endpoints.
  const sourceRef = useRef({
    children: (p: number | null) => getDepartmentChildrenApi(p, includeArchived),
    search: (kw: string) => searchDepartmentsApi(kw, includeArchived),
    pathTree: (id: number) => getDepartmentPathTreeApi(id, includeArchived),
  })
  sourceRef.current = {
    children: options.fetchChildren ?? ((p: number | null) => getDepartmentChildrenApi(p, includeArchived)),
    search: options.fetchSearch ?? ((kw: string) => searchDepartmentsApi(kw, includeArchived)),
    pathTree: options.fetchPathTree ?? ((id: number) => getDepartmentPathTreeApi(id, includeArchived)),
  }

  const [nodeMap, setNodeMap] = useState<Record<number, DepartmentTreeNode>>({})
  const [childIds, setChildIds] = useState<Record<number, number[]>>({})
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const [loadingIds, setLoadingIds] = useState<Set<number>>(new Set())
  const [initialLoading, setInitialLoading] = useState(autoLoad)
  const [rootRetry, setRootRetry] = useState(0)

  const search = useSubjectSearch<DepartmentSearchResult>({
    emptyByDefault: true,
    scopeKey: cacheKey,
    fetchPage: async keyword => ({ data: [await sourceRef.current.search(keyword)], total: 1 }),
  })
  const searchResult = search.rows[0] ?? null
  const keyword = search.keyword
  const setKeyword = search.changeKeyword
  const searching = search.loading

  // Refs so callbacks stay stable yet read live state (avoids re-fetch storms).
  const childIdsRef = useRef(childIds)
  childIdsRef.current = childIds
  const expandedRef = useRef(expanded)
  expandedRef.current = expanded
  const activeKeyRef = useRef(cacheKey)
  activeKeyRef.current = cacheKey
  // The cacheKey (data source) the current normalized state belongs to, so a
  // source switch on a still-mounted hook drops the previous scope's tree.
  const loadedKeyRef = useRef<string | null>(null)

  const fetchLayer = useCallback(
    async (parentId: number | null): Promise<DepartmentTreeNode[] | null> => {
      const res = await queryClient.fetchQuery(
          [cacheKey, "children", parentId],
          () => sourceRef.current.children(parentId),
          { staleTime: 30_000 }
        ).catch((error: unknown) => {
          if (isCancelledError(error)) return null
          throw error
        })
      return (res as DepartmentTreeNode[] | null) ?? null
    },
    [queryClient, cacheKey]
  )

  const storeLayer = useCallback(
    (parentId: number | null, layer: DepartmentTreeNode[]) => {
      if (activeKeyRef.current !== cacheKey) return
      const key = parentId ?? ROOT_KEY
      const visible = excludeSubtreePath
        ? layer.filter((n) => !(n.path && n.path.startsWith(excludeSubtreePath)))
        : layer
      setNodeMap((prev) => {
        const next = { ...prev }
        for (const n of visible) next[n.id] = { ...n, children: [] }
        return next
      })
      setChildIds((prev) => ({ ...prev, [key]: visible.map((n) => n.id) }))
    },
    [cacheKey, excludeSubtreePath]
  )

  const loadChildren = useCallback(
    async (parentId: number, retry = false): Promise<void> => {
      if (activeKeyRef.current !== cacheKey || (!retry && childIdsRef.current[parentId])) return
      setLoadingIds((prev) => new Set(prev).add(parentId))
      try {
        if (retry) await queryClient.invalidateQueries([cacheKey, "children", parentId])
        if (activeKeyRef.current !== cacheKey) return
        const layer = await fetchLayer(parentId)
        if (layer) storeLayer(parentId, layer)
      } finally {
        if (activeKeyRef.current === cacheKey) {
          setLoadingIds((prev) => {
            const next = new Set(prev)
            next.delete(parentId)
            return next
          })
        }
      }
    },
    [cacheKey, fetchLayer, queryClient, storeLayer]
  )

  const toggle = useCallback(
    (node: DepartmentTreeNode) => {
      if (!node.has_children) return
      const next = new Set(expandedRef.current)
      if (next.has(node.id)) next.delete(node.id)
      else {
        next.add(node.id)
        void loadChildren(node.id).catch(showApiError)
      }
      expandedRef.current = next
      setExpanded(next)
    },
    [loadChildren]
  )

  const reloadLayer = useCallback(
    async (parentId: number | null) => {
      const queryKey = [cacheKey, "children", parentId]
      await queryClient.cancelQueries({ queryKey, exact: true })
      await queryClient.invalidateQueries({ queryKey, exact: true, refetchType: "none" })
      if (activeKeyRef.current !== cacheKey) return
      const layer = await fetchLayer(parentId)
      if (layer) storeLayer(parentId, layer)
    },
    [queryClient, cacheKey, fetchLayer, storeLayer]
  )

  const retryLayer = (parentId: number | null) => {
    if (parentId !== null) {
      void loadChildren(parentId, true).catch(showApiError)
      return
    }
    if (!childIdsRef.current[ROOT_KEY]) {
      setRootRetry((value) => value + 1)
      return
    }
    setInitialLoading(true)
    void reloadLayer(null).catch(showApiError).finally(() => {
      if (activeKeyRef.current === cacheKey) setInitialLoading(false)
    })
  }

  const refreshAll = useCallback(async () => {
    await queryClient.invalidateQueries([cacheKey, "children"])
    const keys = Object.keys(childIdsRef.current).map(Number)
    for (const key of keys) {
      const parentId = key === ROOT_KEY ? null : key
      const layer = await fetchLayer(parentId)
      if (layer) storeLayer(parentId, layer)
    }
  }, [queryClient, cacheKey, fetchLayer, storeLayer])

  // Root layer — fetched when enabled (autoLoad). Tying autoLoad to e.g. a
  // popover's open state defers the request until a picker is actually opened,
  // so closed pickers on a page cost nothing.
  useEffect(() => {
    if (!autoLoad) return
    const keyChanged = loadedKeyRef.current !== null && loadedKeyRef.current !== cacheKey
    // Same source already loaded (e.g. a popover reopening) → nothing to do.
    if (!keyChanged && childIdsRef.current[ROOT_KEY]) return
    // Switching data source (cacheKey) on a mounted hook → drop the previous
    // scope's normalized state so we never render the wrong-scope tree. Mutate
    // the ref synchronously so the load guard + loadChildren see it immediately.
    if (keyChanged) {
      childIdsRef.current = {}
      setNodeMap({})
      setChildIds({})
      setExpanded(new Set())
      setLoadingIds(new Set())
    }
    loadedKeyRef.current = cacheKey
    let cancelled = false
    setInitialLoading(true)
    ;(async () => {
      const roots = await fetchLayer(null)
      if (cancelled || !roots) return
      storeLayer(null, roots)
      if (autoExpandRoots) {
        setExpanded(new Set(roots.filter((n) => n.has_children).map((n) => n.id)))
        await Promise.all(roots.filter((n) => n.has_children).map((n) => loadChildren(n.id)))
      }
    })().catch(showApiError).finally(() => { if (!cancelled) setInitialLoading(false) })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoLoad, cacheKey, rootRetry])

  const reveal = useCallback(
    async (deptInternalId: number, { refresh = false } = {}): Promise<number[]> => {
      if (activeKeyRef.current !== cacheKey) return []
      const res = await sourceRef.current.pathTree(deptInternalId)
      const tree = (res as DepartmentSearchResult | null) ?? null
      if (activeKeyRef.current !== cacheKey || !tree?.roots.length) return []
      const chain = chainOf(tree.roots)
      const ancestors = chain.slice(0, -1)
      // Ensure the root layer + every ancestor's FULL child layer is loaded, then
      // expand the chain so the target is reachable with its real siblings.
      // After a create, refresh both the parent row and its child list. The row
      // may still be cached as a leaf until its containing layer is refreshed.
      if (refresh && ancestors.length < 2) {
        await reloadLayer(null)
      } else if (!childIdsRef.current[ROOT_KEY]) {
        const roots = await fetchLayer(null)
        if (roots) storeLayer(null, roots)
      }
      for (const [index, parentId] of ancestors.entries()) {
        if (refresh && index >= ancestors.length - 2) await reloadLayer(parentId)
        else await loadChildren(parentId)
      }
      if (activeKeyRef.current !== cacheKey) return []
      setExpanded((prev) => new Set([...prev, ...ancestors]))
      return chain
    },
    [cacheKey, fetchLayer, storeLayer, loadChildren, reloadLayer]
  )

  const matchedIds = new Set<number>()
  if (searchResult) collectMatched(searchResult.roots, matchedIds)

  return {
    rootIds: childIds[ROOT_KEY] ?? [],
    getNode: (id) => nodeMap[id],
    getChildIds: (id) => childIds[id],
    expanded,
    loadingIds,
    initialLoading,
    hasLayerError: (parentId) => queryClient.getQueryState([cacheKey, "children", parentId])?.status === "error",
    retryLayer,
    toggle,
    reloadLayer,
    refreshAll,
    keyword,
    setKeyword,
    searchMode: !!search.normalized,
    searchRoots: pruneExcluded(searchResult?.roots ?? [], excludeSubtreePath),
    searching,
    searchFailed: search.failed,
    searchTooLong: search.tooLong,
    retrySearch: search.retry,
    searchInputProps: search.inputProps,
    truncated: searchResult?.truncated ?? false,
    matchedIds,
    reveal,
  }
}
