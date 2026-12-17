import { resolveUserAvatarUrl } from '@bisheng/identity';
import { Button, Checkbox, SearchInput, UserAvatar } from '@bisheng/ui';
import { LoadingState } from "@/components/bs-icons/loading/LoadingState"
import { useSubjectSearch } from "./useSubjectSearch"
import { SubjectBusinessId, SubjectSearchStatus } from "./SubjectSearchStatus"
import { useLazyDepartmentTree } from "@/components/bs-comp/department"

import { Popover, PopoverContent, PopoverTrigger } from "@/components/bs-ui/popover"
import {
  getDepartmentChildrenApi,
  getDepartmentMembersApi,
  getDepartmentPathTreeApi,
  searchGlobalMembersApi,
} from "@/controllers/API/department"
import { getUsersApi } from "@/controllers/API/user"
import { showApiError } from "@/controllers/request"
import type { DepartmentSearchResult, DepartmentTreeNode } from "@/types/api/department"
import { Building2, ChevronDown, ChevronRight, X } from "lucide-react"
import { useCallback, useEffect, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"

export type DepartmentUserOption = {
  label: string
  value: number
  avatar?: string | null
  /** Business ID for display; the internal value remains the submission identity. */
  external_id?: string | null
  /** Resolved from the organization tree for immediate display in edit forms. */
  department_path?: string
}

export interface DepartmentUserCandidateSource {
  cacheKey: string
  fetchPage: (keyword: string, page: number, signal: AbortSignal) => Promise<{ data: UserListItem[]; total: number }>
}

interface DepartmentUsersSelectProps {
  candidateSource?: DepartmentUserCandidateSource
  value: DepartmentUserOption[]
  onChange: (v: DepartmentUserOption[]) => void
  multiple?: boolean
  disabled?: boolean
  lockedValues?: number[]
  placeholder?: string
  searchPlaceholder?: string
  className?: string
  /** When set, the picker only renders the subtree rooted at this department's
   * internal id (Tenant admin/member pickers). F038: the lazy tree is rooted at
   * this id instead of the scope root. */
  rootDeptId?: number | null
  /** Optional message shown when the (sub)tree has no selectable members. */
  emptyMessage?: string
  /** Keep only IDs accepted by the caller's save-time validation. */
  filterUserIds?: (ids: number[], signal?: AbortSignal) => Promise<number[]>
}

type UserListItem = {
  user_id: number
  user_name: string
  avatar?: string | null
  external_id?: string | null
  dept_id?: number | string | null
  department_id?: number | null
  // F038: primary-department full path resolved by the backend (with_department_path),
  // so the flat user search shows the org path without per-department path-tree calls.
  department_path?: string | null
}

const TREE_INDENT_PER_LEVEL = 22

export default function DepartmentUsersSelect({
  value,
  onChange,
  multiple = true,
  disabled = false,
  lockedValues = [],
  placeholder,
  searchPlaceholder,
  className = "",
  rootDeptId,
  emptyMessage,
  filterUserIds,
  candidateSource,
}: DepartmentUsersSelectProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const [deptUsersMap, setDeptUsersMap] = useState<Record<number, DepartmentUserOption[]>>({})
  const [loadingDeptIds, setLoadingDeptIds] = useState<Set<number>>(new Set())

  // F038: lazy department tree (browse). When rootDeptId is set, the root layer
  // is that department itself (resolved via path-tree), so the picker is scoped
  // to its subtree without slicing a full client-side tree.
  const tree = useLazyDepartmentTree(
    rootDeptId != null
      ? {
          autoLoad: open && !candidateSource,
          autoExpandRoots: true,
          cacheKey: `dept-users:${rootDeptId}`,
          fetchChildren: async (parentId) => {
            if (parentId === null) {
              const pt = await getDepartmentPathTreeApi(rootDeptId, false)
              let cur = (pt as DepartmentSearchResult | null)?.roots?.[0]
              while (cur?.children?.[0]) cur = cur.children[0]
              return cur ? [cur] : []
            }
            return getDepartmentChildrenApi(parentId, false)
          },
          // The hook's own (department-name) search is unused here — this picker
          // runs its own user-name search — so this is a never-called no-op.
          fetchSearch: () => Promise.resolve({ roots: [], total_matches: 0, truncated: false }),
          fetchPathTree: (id) => getDepartmentPathTreeApi(id, false),
        }
      : { autoLoad: open && !candidateSource, autoExpandRoots: true, cacheKey: "dept-users" }
  )

  const selectedMap = useMemo(() => {
    const map = new Map<number, DepartmentUserOption>()
    for (const v of value || []) map.set(Number(v.value), { ...v, value: Number(v.value) })
    return map
  }, [value])

  const lockedSet = useMemo(() => new Set(lockedValues.map((x) => Number(x))), [lockedValues])

  const loadDeptUsers = useCallback(
    async (node: DepartmentTreeNode) => {
      const did = Number(node.id)
      if (!did || loadingDeptIds.has(did) || deptUsersMap[did]) return
      setLoadingDeptIds((prev) => new Set(prev).add(did))
      try {
        const res = await getDepartmentMembersApi(node.dept_id, {
          page: 1,
          limit: 200,
          keyword: "",
          is_primary: rootDeptId != null ? 1 : undefined,
        })
        const users = (res?.data || []).map((u) => ({
          value: Number(u.user_id),
          label: u.user_name,
          avatar: u.avatar,
          external_id: u.external_id ?? u.person_id ?? null,
        }))
        const allowed = filterUserIds ? new Set(await filterUserIds(users.map((u) => u.value))) : null
        setDeptUsersMap((prev) => ({ ...prev, [did]: allowed ? users.filter((u) => allowed.has(u.value)) : users }))
      } catch (error) {
        // Never expose unvalidated candidates or retry indefinitely from render.
        setDeptUsersMap((prev) => ({ ...prev, [did]: [] }))
        showApiError(error)
      } finally {
        setLoadingDeptIds((prev) => {
          const next = new Set(prev)
          next.delete(did)
          return next
        })
      }
    },
    [deptUsersMap, loadingDeptIds, rootDeptId, filterUserIds],
  )

  const search = useSubjectSearch<UserListItem>({
    enabled: open,
    emptyByDefault: !candidateSource,
    scopeKey: candidateSource?.cacheKey ?? String(rootDeptId ?? "all"),
    fetchPage: async (keyword, page, signal) => {
      if (candidateSource) return candidateSource.fetchPage(keyword, page, signal)
      const result = rootDeptId != null
        ? await searchGlobalMembersApi({ keyword, page, limit: 50, rootDeptId }, { signal })
        : await getUsersApi({ name: keyword, page, pageSize: 50, withDepartmentPath: true }, { signal })
      const users: UserListItem[] = (result?.data || []).map(user => ({ ...user,
        department_path: "primary_department_path" in user ? String(user.primary_department_path ?? "") : user.department_path,
      }))
      const allowed = filterUserIds ? new Set(await filterUserIds(users.map(user => user.user_id), signal)) : null
      return { data: allowed ? users.filter(user => allowed.has(user.user_id)) : users, total: result.total, consumed: users.length }
    },
  })
  const searchingUsers = search.loading
  const searchedUsers = search.rows
  const changeSearchKeyword = search.changeKeyword
  useEffect(() => { if (!open) changeSearchKeyword("") }, [open, changeSearchKeyword])

  const setPicked = (user: DepartmentUserOption, departmentPath: string) => {
    const id = Number(user.value)
    if (lockedSet.has(id) || search.loading || search.tooLong || search.failed) return
    const row: DepartmentUserOption = {
      value: id,
      label: user.label,
      external_id: user.external_id ?? null,
      department_path: departmentPath.trim() || undefined,
    }
    if (multiple) {
      if (selectedMap.has(id)) onChange((value || []).filter((x) => Number(x.value) !== id))
      else onChange([...(value || []), row])
      return
    }
    onChange([row])
    setOpen(false)
  }

  const handleExpand = (node: DepartmentTreeNode) => {
    tree.toggle(node)
    void loadDeptUsers(node)
  }

  const displayText = useMemo(() => {
    if (!value?.length) return placeholder || t("system.selectUser")
    if (value.length === 1) return value[0].label
    return `${placeholder || t("system.selectUser")} (${value.length})`
  }, [placeholder, t, value])

  const keywordTrim = search.normalized

  const renderUserRow = (u: DepartmentUserOption, depth: number, departmentPath: string) => {
    const selected = selectedMap.has(Number(u.value))
    const locked = lockedSet.has(Number(u.value))
    return (
      <div
        key={`u-${u.value}-${departmentPath}`}
        className={`flex items-center rounded-md py-1.5 pl-1.5 pr-2 text-sm ${
          locked ? "opacity-60" : "cursor-pointer hover:bg-accent"
        }`}
        onClick={() => setPicked(u, departmentPath)}
      >
        <div className="relative shrink-0 self-stretch" style={{ width: depth * TREE_INDENT_PER_LEVEL }} aria-hidden />
        <Checkbox className="peer" checked={selected} disabled={locked} onClick={(e) => e.stopPropagation()} onCheckedChange={() => setPicked(u, departmentPath)} />
        <UserAvatar className="mx-1.5 size-3.5" fallbackClassName="text-[9px]" name={u.label}
          src={resolveUserAvatarUrl(u.avatar, __APP_ENV__.BASE_URL)} />
        <span className="truncate">{u.label}</span>
        <SubjectBusinessId value={u.external_id} />
      </div>
    )
  }

  // Browse render: a dept node + (when expanded) its users and child depts.
  const renderDeptNode = (node: DepartmentTreeNode, depth: number, ancestorNames: string[]) => {
    const did = Number(node.id)
    const isExpanded = tree.expanded.has(did)
    const shouldShowRows = !node.has_children || isExpanded
    const pathLabel = [...ancestorNames, node.name].filter(Boolean).join(" / ")
    const childIds = tree.getChildIds(did)
    const childNodes = (childIds ?? [])
      .map((id) => tree.getNode(id))
      .filter((n): n is DepartmentTreeNode => !!n)
    const users = deptUsersMap[did] || []
    if (shouldShowRows && !deptUsersMap[did] && !loadingDeptIds.has(did)) void loadDeptUsers(node)

    return (
      <div key={`d-${did}`}>
        <div className="group flex items-center rounded-md py-1.5 pl-1.5 pr-2 text-sm hover:bg-accent">
          <div className="relative shrink-0 self-stretch" style={{ width: depth * TREE_INDENT_PER_LEVEL }} aria-hidden />
          {node.has_children ? (
            <button
              className="mr-1 flex h-4 w-4 shrink-0 items-center justify-center rounded p-0.5 hover:bg-muted"
              onClick={(e) => {
                e.stopPropagation()
                handleExpand(node)
              }}
            >
              {tree.loadingIds.has(did) ? (
                <LoadingState size="inline" />
              ) : isExpanded ? (
                <ChevronDown className="h-3.5 w-3.5" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" />
              )}
            </button>
          ) : (
            <span className="mr-1 block h-4 w-4 shrink-0" />
          )}
          <Building2 className="mr-1.5 h-4 w-4 shrink-0 text-muted-foreground" />
          <span className="truncate font-medium">{node.name}</span>
        </div>
        {shouldShowRows && (
          <>
            {loadingDeptIds.has(did) && (
              <div className="flex items-center py-1 pl-1.5 text-xs text-muted-foreground">
                <div className="shrink-0" style={{ width: (depth + 1) * TREE_INDENT_PER_LEVEL }} aria-hidden />
                <LoadingState size="inline" />
              </div>
            )}
            {users.map((u) => renderUserRow(u, depth + 1, pathLabel))}
            {rootDeptId === did &&
              !node.has_children &&
              deptUsersMap[did] &&
              users.length === 0 && (
                <div className="px-2 py-3 text-center text-sm text-muted-foreground">
                  {emptyMessage || t("subjectSearch.emptyUsers")}
                </div>
              )}
            {childNodes.map((c) => renderDeptNode(c, depth + 1, [...ancestorNames, node.name]))}
          </>
        )}
      </div>
    )
  }

  const browseRoots = tree.rootIds
    .map((id) => tree.getNode(id))
    .filter((n): n is DepartmentTreeNode => !!n)

  return (
    <Popover open={open} onOpenChange={setOpen} modal={false}>
      <div className={`w-full ${className}`.trim()}>
        <PopoverTrigger asChild>
          <Button type="button" variant="outlined" disabled={disabled} className="h-auto min-h-9 w-full justify-between px-3 py-1.5 font-normal" color="default">
            <span className="min-w-0 flex-1 truncate text-left">{displayText}</span>
            <ChevronDown className="ml-2 h-4 w-4 shrink-0 opacity-60" />
          </Button>
        </PopoverTrigger>
        {value?.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {value.map((v) => (
              <span
                key={v.value}
                className="inline-flex items-center gap-1 rounded-md border bg-muted/40 px-2 py-0.5 text-xs text-foreground"
              >
                {v.label} <SubjectBusinessId value={v.external_id} />
                {!disabled && !lockedSet.has(Number(v.value)) && (
                  <X
                    className="h-3 w-3 cursor-pointer text-muted-foreground hover:text-foreground"
                    onClick={(event) => {
                      event.preventDefault()
                      event.stopPropagation()
                      onChange((value || []).filter((x) => Number(x.value) !== Number(v.value)))
                    }}
                  />
                )}
              </span>
            ))}
          </div>
        )}
      </div>
      <PopoverContent
        align="start"
        sideOffset={4}
        collisionPadding={12}
        className="w-[var(--radix-popover-trigger-width)] min-w-[260px] max-w-[calc(100vw_-_2rem)] overflow-hidden p-2"
        style={{ maxHeight: "min(520px, var(--radix-popover-content-available-height, 520px))" }}
      >
        <div
          className="flex min-h-0 flex-col gap-2 overflow-hidden"
          style={{ maxHeight: "min(504px, calc(var(--radix-popover-content-available-height, 520px) - 1rem))" }}
        >
          <SearchInput placeholder={searchPlaceholder || t("subjectSearch.userPlaceholder")} {...search.inputProps} className={"mb-1 shrink-0"} />
          <div
            className="min-h-0 flex-1 overflow-y-auto rounded-md border"
            // Radix popover portaled outside the Dialog's react-remove-scroll
            // shard preventDefaults wheel; drive scrollTop manually.
            onScroll={(event) => {
              const element = event.currentTarget
              if ((keywordTrim || candidateSource) && element.scrollTop + element.clientHeight >= element.scrollHeight - 40) search.loadMore()
            }}
            onWheel={(e) => {
              e.currentTarget.scrollTop += e.deltaY
              if ((keywordTrim || candidateSource) && e.currentTarget.scrollTop + e.currentTarget.clientHeight >= e.currentTarget.scrollHeight - 40) search.loadMore()
            }}
          >
            {search.tooLong || search.failed ? <SubjectSearchStatus tooLong={search.tooLong} failed={search.failed} onRetry={search.retry} /> : keywordTrim || candidateSource ? (
              // Search mode: a flat list of matched users (by name), each labeled
              // with its resolved department path (lazy, no full tree to bucket into).
              searchingUsers ? (
                <LoadingState branded={false} className="min-h-24 px-2 py-4" />
              ) : searchedUsers.length === 0 ? (
                <div className="py-4 text-center text-sm text-muted-foreground">
                  {emptyMessage || t("subjectSearch.emptyUsers")}
                </div>
              ) : (
                searchedUsers.map((u) => {
                  const deptLabel = u.department_path ?? ""
                  const option = { value: u.user_id, label: u.user_name, external_id: u.external_id }
                  return (
                    <div
                      key={`su-${u.user_id}`}
                      className={`flex items-center rounded-md py-1.5 pl-1.5 pr-2 text-sm ${
                        lockedSet.has(Number(u.user_id)) ? "opacity-60" : "cursor-pointer hover:bg-accent"
                      }`}
                      onClick={() => setPicked(option, deptLabel)}
                    >
                      <Checkbox className="peer"
                        checked={selectedMap.has(Number(u.user_id))}
                        disabled={lockedSet.has(Number(u.user_id))}
                        onClick={(e) => e.stopPropagation()}
                        onCheckedChange={() => setPicked(option, deptLabel)}
                      />
                      <UserAvatar className="mx-1.5 size-3.5" fallbackClassName="text-[9px]" name={u.user_name}
                        src={resolveUserAvatarUrl(u.avatar, __APP_ENV__.BASE_URL)} />
                      <span className="truncate">{u.user_name}</span>
                      <SubjectBusinessId value={u.external_id} />
                      {deptLabel && <span className="ml-auto truncate pl-2 text-xs text-muted-foreground">{deptLabel}</span>}
                    </div>
                  )
                })
              )
            ) : tree.initialLoading ? (
              <LoadingState branded={false} className="min-h-24 py-4" />
            ) : browseRoots.length === 0 ? (
              <div className="py-4 text-center text-sm text-muted-foreground">
                {emptyMessage || t("subjectSearch.emptyUsers")}
              </div>
            ) : (
              browseRoots.map((n) => renderDeptNode(n, 0, []))
            )}
          </div>
          {!!(keywordTrim || candidateSource) && !search.loading && !search.failed && !search.tooLong && searchedUsers.length < search.total && <button type="button" onClick={search.loadMore}>{t("subjectSearch.loadMore")}</button>}
        </div>
      </PopoverContent>
    </Popover>
  )
}
