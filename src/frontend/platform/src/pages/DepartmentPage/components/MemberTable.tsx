// @ts-strict-ignore
import { Badge } from "@/components/bs-ui/badge"
import { Button } from "@/components/bs-ui/button"
import { SearchInput } from "@/components/bs-ui/input"
import AutoPagination from "@/components/bs-ui/pagination/autoPagination"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/bs-ui/select"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/bs-ui/table"
import {
  useResizableColumns,
} from "@/components/bs-ui/table/useResizableColumns"
import { cname } from "@/components/bs-ui/utils"
import { toast } from "@/components/bs-ui/toast/use-toast"
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/bs-ui/tooltip"
import {
  getDepartmentAdminsApi,
  getDepartmentMembersApi,
  getDepartmentPathTreeApi,
  searchGlobalMembersApi,
  type GlobalMemberSearchRow,
} from "@/controllers/API/department"
import { disableUserApi } from "@/controllers/API/user"
import { captureAndAlertRequestErrorHoc } from "@/controllers/request"
import { userContext } from "@/contexts/userContext"
import UserPwdModal from "@/pages/LoginPage/UserPwdModal"
import type {
  DepartmentAdmin,
  DepartmentMember,
  DepartmentSearchResult,
  DepartmentTreeNode,
} from "@/types/api/department"
import { formatUserDisplayName } from "@/utils/userDisplayName"
import { Loader2 } from "lucide-react"
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { CreateLocalMemberDialog } from "./CreateLocalMemberDialog"
import { DepartmentMemberList } from "./DepartmentMemberList"
import { OrganizationMemberEditDialog } from "./OrganizationMemberEditDialog"

interface MemberTableProps {
  deptId: string
  deptName: string
  dept?: DepartmentTreeNode | null
  isArchived?: boolean
  onChanged: () => void
  /** 父级在部门设置等变更后递增，用于在不切换部门时强制重新拉取成员（如部门管理员 FGA 更新后刷新「角色」列） */
  membersRefreshSignal?: number
  /** 全组织搜索定位后高亮该用户行 */
  highlightUserId?: number | null
  onHighlightConsumed?: () => void
  /** 点击全组织搜索结果时，通知父级切换部门并滚动左侧树 */
  onRequestLocateMember?: (payload: {
    primaryDeptDeptId: string
    userId: number
  }) => void | Promise<void>
}

export function MemberTable({
  deptId,
  deptName,
  dept = null,
  isArchived = false,
  onChanged,
  membersRefreshSignal = 0,
  highlightUserId = null,
  onHighlightConsumed,
  onRequestLocateMember,
}: MemberTableProps) {
  const { t } = useTranslation()
  const { user } = useContext(userContext)
  const userPwdModalRef = useRef<{ open: (userId: string | number) => void } | null>(null)
  const [members, setMembers] = useState<DepartmentMember[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState("")
  const [isPrimaryFilter, setIsPrimaryFilter] = useState<string>("all")
  const [addOpen, setAddOpen] = useState(false)
  const [editMember, setEditMember] = useState<DepartmentMember | null>(null)
  const [memberScope, setMemberScope] = useState<"dept" | "org">("dept")
  const [globalRows, setGlobalRows] = useState<GlobalMemberSearchRow[]>([])
  const [globalTotal, setGlobalTotal] = useState(0)
  const [globalPage, setGlobalPage] = useState(1)
  const [globalLoading, setGlobalLoading] = useState(false)
  const [directAdmins, setDirectAdmins] = useState<DepartmentAdmin[]>([])
  const [inheritedAdmins, setInheritedAdmins] = useState<
    (DepartmentAdmin & { sourceDeptName: string })[]
  >([])
  const pageRef = useRef(page)
  pageRef.current = page
  const memberRequestRef = useRef(0)
  const locatingMemberRef = useRef(false)
  const [locatedMember, setLocatedMember] = useState<{ deptId: string; userId: number } | null>(null)

  useEffect(() => {
    setMemberScope("dept")
    setGlobalPage(1)
    setGlobalRows([])
    setGlobalTotal(0)
  }, [deptId])

  // F038: ancestors (for inherited-admin lookup) come from a path-tree fetch
  // instead of walking a full tree that's no longer passed in. The chain is
  // root→self; everything but the leaf is an ancestor (order doesn't matter —
  // loadAdminSummary flattens + dedups).
  const [ancestorDepartments, setAncestorDepartments] = useState<DepartmentTreeNode[]>([])
  useEffect(() => {
    const internalId = dept?.id
    if (internalId == null) {
      setAncestorDepartments([])
      return
    }
    let cancelled = false
    captureAndAlertRequestErrorHoc(getDepartmentPathTreeApi(internalId)).then((res) => {
      if (cancelled) return
      const pruned = (res as DepartmentSearchResult | null) ?? null
      const chain: DepartmentTreeNode[] = []
      let cur = pruned?.roots?.[0]
      while (cur) {
        chain.push(cur)
        cur = cur.children?.[0]
      }
      setAncestorDepartments(chain.slice(0, -1))
    })
    return () => {
      cancelled = true
    }
  }, [dept?.id])

  const loadAdminSummary = useCallback(() => {
    let cancelled = false
    const run = async () => {
      const direct = await captureAndAlertRequestErrorHoc(
        getDepartmentAdminsApi(deptId)
      )
      if (cancelled) return
      const directRows = Array.isArray(direct) ? direct : []
      const directUserIds = new Set(directRows.map((a) => Number(a.user_id)))
      const inheritedResults = await Promise.all(
        ancestorDepartments.map(async (ancestor) => {
          try {
            const rows = await getDepartmentAdminsApi(ancestor.dept_id)
            return (rows || []).map((row) => ({
              ...row,
              sourceDeptName: ancestor.name,
            }))
          } catch {
            return []
          }
        })
      )
      if (cancelled) return
      const seenInherited = new Set<number>()
      const inheritedRows = inheritedResults
        .flat()
        .filter((row) => {
          const uid = Number(row.user_id)
          if (directUserIds.has(uid) || seenInherited.has(uid)) return false
          seenInherited.add(uid)
          return true
        })
      setDirectAdmins(directRows)
      setInheritedAdmins(inheritedRows)
    }
    void run()
    return () => {
      cancelled = true
    }
  }, [ancestorDepartments, deptId])

  const loadMembers = useCallback(() => {
    if (memberScope !== "dept") return
    const requestId = ++memberRequestRef.current
    const params: Record<string, string | number> = {
      page: pageRef.current,
      limit: 20,
      keyword,
    }
    if (isPrimaryFilter !== "all") {
      params.is_primary = parseInt(isPrimaryFilter, 10)
    }
    if (locatedMember?.deptId === deptId) {
      params.focus_user_id = locatedMember.userId
    }
    captureAndAlertRequestErrorHoc(
      getDepartmentMembersApi(deptId, params)
    ).then((res) => {
      if (requestId !== memberRequestRef.current) return
      if (res) {
        setMembers(res.data)
        setTotal(res.total)
      }
    })
  }, [deptId, keyword, isPrimaryFilter, memberScope, locatedMember])

  useEffect(() => {
    if (memberScope !== "dept") return
    setPage(1)
    pageRef.current = 1
    loadMembers()
    return () => {
      // Ignore an older department/filter response after navigation or unmount.
      memberRequestRef.current += 1
    }
  }, [deptId, keyword, isPrimaryFilter, memberScope, loadMembers])

  useEffect(() => {
    if (membersRefreshSignal === 0) return
    if (memberScope !== "dept") return
    loadMembers()
  }, [membersRefreshSignal, loadMembers, memberScope])

  useEffect(() => loadAdminSummary(), [loadAdminSummary, membersRefreshSignal])

  const loadGlobalMembers = useCallback(() => {
    const kw = keyword.trim()
    if (!kw) {
      setGlobalRows([])
      setGlobalTotal(0)
      setGlobalLoading(false)
      return
    }
    setGlobalLoading(true)
    captureAndAlertRequestErrorHoc(
      searchGlobalMembersApi({ keyword: kw, page: globalPage, limit: 20 })
    ).then((res) => {
      setGlobalLoading(false)
      if (res) {
        setGlobalRows(res.data)
        setGlobalTotal(res.total)
      }
    })
  }, [keyword, globalPage])

  useEffect(() => {
    if (memberScope !== "org") return
    setGlobalPage(1)
  }, [keyword, memberScope])

  useEffect(() => {
    if (memberScope !== "org") return
    const t = window.setTimeout(() => void loadGlobalMembers(), 280)
    return () => window.clearTimeout(t)
  }, [memberScope, keyword, globalPage, loadGlobalMembers])

  useEffect(() => {
    if (memberScope !== "dept" || highlightUserId == null) return
    const hit = members.some((m) => m.user_id === highlightUserId)
    if (!hit) return
    const t = window.setTimeout(() => {
      const el = document.querySelector(
        `[data-member-row="${highlightUserId}"]`
      )
      el?.scrollIntoView({ block: "nearest", behavior: "smooth" })
      onHighlightConsumed?.()
    }, 120)
    return () => window.clearTimeout(t)
  }, [members, highlightUserId, memberScope, onHighlightConsumed])

  const handlePageChange = useCallback(
    (p: number) => {
      setPage(p)
      pageRef.current = p
      loadMembers()
    },
    [loadMembers]
  )

  const handleGlobalPageChange = useCallback((p: number) => {
    setGlobalPage(p)
  }, [])

  const pendingRef = useRef(new Set<number>())
  const [pendingIds, setPendingIds] = useState<ReadonlySet<number>>(new Set())
  const reloadRef = useRef(loadMembers)
  reloadRef.current = loadMembers

  const handleToggleEnabled = async ({ user_id: id }: DepartmentMember, enabled: boolean) => {
    if (isArchived || pendingRef.current.has(id)) return
    pendingRef.current.add(id)
    setPendingIds(new Set(pendingRef.current))
    try {
      const saved = await captureAndAlertRequestErrorHoc(
        disableUserApi(id, enabled ? 0 : 1).then(() => true)
      )
      if (saved !== true) return
      setMembers((list) => list.map((m) => m.user_id === id ? { ...m, enabled, disable_source: null } : m))
      reloadRef.current()
      toast({
        title: t("prompt"),
        description: t(enabled ? "bs:department.accountEnabledToast" : "bs:department.accountDisabledToast"),
        variant: "success",
      })
      onChanged()
    } finally {
      pendingRef.current.delete(id)
      setPendingIds(new Set(pendingRef.current))
    }
  }

  const handleAdded = useCallback(() => {
    setAddOpen(false)
    loadMembers()
    onChanged()
  }, [loadMembers, onChanged])

  const handleEditUser = useCallback((m: DepartmentMember) => {
    if (isArchived) return
    setEditMember(m)
  }, [isArchived])

  const handleEditClose = useCallback(() => {
    setEditMember(null)
  }, [])

  const handleEditSaved = useCallback(() => {
    setEditMember(null)
    loadMembers()
    onChanged()
  }, [loadMembers, onChanged])

  const memberCols = useMemo(
    () => [
      { defaultWidth: 160, minWidth: 120 },
      { defaultWidth: 120, minWidth: 96 },
      { defaultWidth: 180, minWidth: 120 },
      { defaultWidth: 180, minWidth: 120 },
      { defaultWidth: 160, minWidth: 120 },
      { defaultWidth: 88, minWidth: 72 },
      { defaultWidth: 168, minWidth: 120 },
    ],
    []
  )
  const mrc = useResizableColumns(memberCols)
  const memberLastCol = memberCols.length - 1

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="flex gap-0.5 rounded-md bg-muted p-0.5">
          <button
            type="button"
            className={cname(
              "rounded px-3 py-1.5 text-sm transition-colors",
              memberScope === "dept"
                ? "bg-background text-foreground shadow"
                : "text-muted-foreground hover:text-foreground"
            )}
            onClick={() => setMemberScope("dept")}
          >
            {t("bs:department.memberSearchScopeCurrent")}
          </button>
          <button
            type="button"
            className={cname(
              "rounded px-3 py-1.5 text-sm transition-colors",
              memberScope === "org"
                ? "bg-background text-foreground shadow"
                : "text-muted-foreground hover:text-foreground"
            )}
            onClick={() => setMemberScope("org")}
          >
            {t("bs:department.memberSearchScopeOrg")}
          </button>
        </div>
        <SearchInput
          placeholder={t("bs:department.searchMember")}
          className="w-[200px]"
          value={keyword}
          onChange={(e) => {
            setLocatedMember(null)
            setKeyword(e.target.value)
          }}
        />
        {memberScope === "dept" && (
          <Select value={isPrimaryFilter} onValueChange={setIsPrimaryFilter}>
            <SelectTrigger className="w-[120px]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">{t("bs:department.all")}</SelectItem>
              <SelectItem value="1">{t("bs:department.primary")}</SelectItem>
              <SelectItem value="0">{t("bs:department.secondary")}</SelectItem>
            </SelectContent>
          </Select>
        )}
        <div className="flex-1" />
        {memberScope === "dept" && (
          <Button
            size="sm"
            disabled={isArchived}
            className="disabled:cursor-not-allowed"
            onClick={() => {
              if (!isArchived) setAddOpen(true)
            }}
          >
            {t("bs:department.createLocalUser")}
          </Button>
        )}
      </div>
      {memberScope === "org" && (
        <p className="mb-3 text-xs text-muted-foreground">
          {t("bs:department.globalMemberSearchHint")}
        </p>
      )}

      {memberScope === "dept" && (directAdmins.length > 0 || inheritedAdmins.length > 0) && (
        <div className="mb-3 rounded-md border bg-muted/20 px-3 py-2">
          {directAdmins.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs font-medium text-muted-foreground">
                {t("bs:department.directAdmins")}
              </span>
              {directAdmins.map((admin) => (
                <Badge key={admin.user_id} variant="outline">
                  {admin.user_name}
                </Badge>
              ))}
            </div>
          )}
          {inheritedAdmins.length > 0 && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs font-medium text-muted-foreground">
                {t("bs:department.inheritedAdmins")}
              </span>
              {inheritedAdmins.map((admin) => (
                <TooltipProvider key={`${admin.user_id}-${admin.sourceDeptName}`} delayDuration={200}>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Badge variant="secondary" className="cursor-default">
                        {admin.user_name}
                      </Badge>
                    </TooltipTrigger>
                    <TooltipContent>
                      {t("bs:department.inheritedAdminSource", {
                        department: admin.sourceDeptName,
                      })}
                    </TooltipContent>
                  </Tooltip>
                </TooltipProvider>
              ))}
            </div>
          )}
        </div>
      )}

      {memberScope === "org" && (
        <div className="mb-4 rounded-md border">
          {globalLoading && globalRows.length === 0 ? (
            <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              {t("bs:department.memberEditLoading")}
            </div>
          ) : !keyword.trim() ? (
            <div className="py-8 text-center text-sm text-muted-foreground">
              {t("bs:department.globalMemberEmptyKeyword")}
            </div>
          ) : globalRows.length === 0 ? (
            <div className="py-8 text-center text-sm text-muted-foreground">
              {t("bs:department.globalMemberNoResults")}
            </div>
          ) : (
            <>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[160px]">{t("system.username")}</TableHead>
                    <TableHead>{t("bs:department.globalMemberPrimaryPath")}</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {globalRows.map((r) => (
                    <TableRow
                      key={`${r.user_id}-${r.primary_department_dept_id}`}
                      className={cname(
                        onRequestLocateMember && "cursor-pointer hover:bg-accent/60",
                        r.enabled === false && "opacity-90"
                      )}
                      onClick={async () => {
                        if (locatingMemberRef.current) return
                        locatingMemberRef.current = true
                        try {
                          setIsPrimaryFilter("all")
                          setPage(1)
                          pageRef.current = 1
                          setMembers([])
                          setTotal(0)
                          setLocatedMember({ deptId: r.primary_department_dept_id, userId: r.user_id })
                          // Keep the keyword; wait for location before switching scope.
                          await onRequestLocateMember?.({
                            primaryDeptDeptId: r.primary_department_dept_id,
                            userId: r.user_id,
                          })
                          setMemberScope("dept")
                        } finally {
                          locatingMemberRef.current = false
                        }
                      }}
                    >
                      <TableCell className="font-medium">
                        <span className="inline-flex flex-wrap items-center gap-1.5">
                          {formatUserDisplayName({ user_name: r.user_name, person_id: r.external_id })}
                          {r.enabled === false && (
                            <Badge variant="secondary" className="font-normal">
                              {t("bs:department.disabled")}
                            </Badge>
                          )}
                        </span>
                      </TableCell>
                      <TableCell
                        className="max-w-md truncate text-muted-foreground"
                        title={r.primary_department_path}
                      >
                        {r.primary_department_path || "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <div className="flex justify-end border-t px-2 py-2">
                <AutoPagination
                  page={globalPage}
                  pageSize={20}
                  total={globalTotal}
                  showTotal
                  onChange={handleGlobalPageChange}
                />
              </div>
            </>
          )}
        </div>
      )}

      {memberScope === "dept" && (
        <DepartmentMemberList
          members={members}
          mrc={mrc}
          memberLastCol={memberLastCol}
          highlightUserId={highlightUserId}
          isArchived={isArchived}
          isPlatformAdmin={user?.role === "admin"}
          currentUserId={user?.user_id}
          pendingIds={pendingIds}
          onToggleEnabled={handleToggleEnabled}
          onEditUser={handleEditUser}
          onResetPassword={(userId) => { userPwdModalRef.current?.open(userId) }}
        />
      )}

      {memberScope === "dept" && (
      <div className="mt-4 flex justify-end">
        <AutoPagination
          page={page}
          pageSize={20}
          total={total}
          showTotal={true}
          onChange={handlePageChange}
        />
      </div>
      )}

      {addOpen && !isArchived && (
        <CreateLocalMemberDialog
          deptId={deptId}
          deptName={deptName}
          onCreated={handleAdded}
          onClose={() => setAddOpen(false)}
        />
      )}

      <OrganizationMemberEditDialog
        open={Boolean(editMember)}
        deptId={deptId}
        member={editMember}
        onClose={handleEditClose}
        onSaved={handleEditSaved}
      />
      <UserPwdModal ref={userPwdModalRef} />
    </div>
  )
}
