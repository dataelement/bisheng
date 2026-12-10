import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { departmentDisplayName } from "@/components/bs-comp/department/departmentDisplayName";
import { Tooltip as SharedTooltip, TooltipProvider as SharedTooltipProvider } from '@bisheng/ui';
import { Button, Input, Select, notification } from '@bisheng/ui';
import { characterCount, validateNicknameChange } from '@bisheng/identity';
import { isApiError } from '@bisheng/api-client';
import { updateIdentityInput } from '@/components/bs-comp/identity/identityInput';
import { TreeDepartmentSelect } from "@/components/bs-comp/department/TreeDepartmentSelect"
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels"
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm"

import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/bs-ui/dialog"

import { Label } from "@/components/bs-ui/label"


import { cn } from "@/utils"
import {
  applyDepartmentMemberEditApi,
  checkDepartmentMemberDeleteApi,
  deleteDepartmentLocalMemberApi,
  getDepartmentAssignableRolesApi,
  getDepartmentMemberEditFormApi,
  type DepartmentMemberEditForm,
} from "@/controllers/API/department"
import { handleUiRequest, showApiError } from "@/controllers/request"
import { locationContext } from "@/contexts/locationContext"
import { userContext } from "@/contexts/userContext"
import type { DepartmentMember, DepartmentTreeNode } from "@/types/api/department"
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"

interface OrganizationMemberEditDialogProps {
  open: boolean
  deptId: string
  member: DepartmentMember | null
  onClose: () => void
  onSaved: () => void
}

export function OrganizationMemberEditDialog({
  open,
  deptId,
  member,
  onClose,
  onSaved,
}: OrganizationMemberEditDialogProps) {
  const { t } = useTranslation()
  const { user: operator } = useContext(userContext)
  const { multiTenantEnabled } = useContext(locationContext).appConfig
  const isSuperMember = member?.is_global_super || member?.roles.some(role => role.id === 1) ||
    (member?.user_id === operator?.user_id && (operator?.is_global_super || operator?.role === "admin"))
  const selectLabels = useSelectLabels()
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [form, setForm] = useState<DepartmentMemberEditForm | null>(null)
  const [userName, setUserName] = useState("")
  const [serverNicknameError, setServerNicknameError] = useState<string>()
  const savingRef = useRef(false)
  const loadRequestRef = useRef(0)
  const saveConfirmRef = useRef<AbortController | null>(null)
  const nicknameError = form?.edit_mode === 'local_primary' ? validateNicknameChange(userName, form.user.user_name) : undefined
  const handleNicknameValue = (value: string) => { setUserName(value); setServerNicknameError(undefined) }
  const [groupSel, setGroupSel] = useState<Set<number>>(new Set())
  const [primaryRoles, setPrimaryRoles] = useState<Set<number>>(new Set())
  const [affRoleByDept, setAffRoleByDept] = useState<Record<string, Set<number>>>({})
  const [ctxRoles, setCtxRoles] = useState<Set<number>>(new Set())
  const [revokedRoleIds, setRevokedRoleIds] = useState<Set<number>>(new Set())
  const [primaryDeptInternalId, setPrimaryDeptInternalId] = useState<number | null>(null)
  const [primaryAssignableList, setPrimaryAssignableList] = useState<
    { id: number; role_name: string }[]
  >([])

  const resetLocal = useCallback(() => {
    setForm(null)
    setUserName("")
    setServerNicknameError(undefined)
    setGroupSel(new Set())
    setPrimaryRoles(new Set())
    setAffRoleByDept({})
    setCtxRoles(new Set())
    setRevokedRoleIds(new Set())
    setPrimaryDeptInternalId(null)
    setPrimaryAssignableList([])
  }, [])

  const load = useCallback(async () => {
    if (!member) return
    const requestId = ++loadRequestRef.current
    setLoading(true)
    try {
      const data = await getDepartmentMemberEditFormApi(deptId, member.user_id)
      if (requestId !== loadRequestRef.current) return
      if (!data) {
        notification.open({ type: "warning", title: String(t("prompt") ?? ''), description: String(t("bs:department.memberEditLoadFailed") ?? '') })
        return
      }
      setForm(data)
      setRevokedRoleIds(new Set())
      setUserName(data.user.user_name)
      setServerNicknameError(undefined)
      setGroupSel(new Set(data.current_group_ids))
      if (data.edit_mode === "affiliate") {
        setCtxRoles(new Set(data.context_role_ids))
      } else {
        const pr = new Set(data.primary_department?.role_ids ?? [])
        setPrimaryRoles(pr)
        const m: Record<string, Set<number>> = {}
        for (const row of data.affiliate_rows) {
          m[row.dept_id] = new Set(row.role_ids)
        }
        setAffRoleByDept(m)
        if (data.can_change_primary && data.primary_department?.id != null) {
          setPrimaryDeptInternalId(data.primary_department.id)
          const key = data.primary_department.dept_id
          setPrimaryAssignableList(
            (data.assignable_roles_catalog[key] ?? []).map((r) => ({
              id: r.id,
              role_name: r.role_name,
            }))
          )
        } else {
          setPrimaryDeptInternalId(null)
          setPrimaryAssignableList(
            (data.primary_department
              ? data.assignable_roles_catalog[data.primary_department.dept_id] ?? []
              : []
            ).map((r) => ({ id: r.id, role_name: r.role_name }))
          )
        }
      }
    } finally {
      if (requestId === loadRequestRef.current) setLoading(false)
    }
  }, [deptId, member, t])

  useEffect(() => {
    if (open && member) void load().catch(showApiError)
    if (!open) resetLocal()
    return () => { loadRequestRef.current += 1; saveConfirmRef.current?.abort() }
  }, [open, member, load, resetLocal])

  const handlePrimaryDeptChange = useCallback(
    async (deptInternalId: number | null, node: DepartmentTreeNode | null) => {
      if (deptInternalId == null || !node) return
      setPrimaryDeptInternalId(deptInternalId)
      const rows = await getDepartmentAssignableRolesApi(node.dept_id)
      const list = Array.isArray(rows) ? rows : []
      setPrimaryAssignableList(list.map((r: { id: number; role_name: string }) => ({
        id: r.id,
        role_name: r.role_name,
      })))
      setPrimaryRoles((prev) => {
        const allowed = new Set(list.map((r: { id: number }) => r.id))
        return new Set([...prev].filter((rid) => allowed.has(rid)))
      })
    },
    []
  )

  const primaryRoleOptions = useMemo(() => {
    if (!form || form.edit_mode === "affiliate") return []
    if (primaryAssignableList.length) return primaryAssignableList
    const key = form.primary_department?.dept_id
    if (!key) return []
    return (form.assignable_roles_catalog[key] ?? []).map((r) => ({
      id: r.id,
      role_name: r.role_name,
    }))
  }, [form, primaryAssignableList])

  // Role grants are stored per (user, role) with no department dimension, so the
  // per-department dropdowns share one underlying grant. A role offered in several
  // dropdowns — a global role, or a parent-department role also selectable in a
  // child department — is re-granted on save as long as it stays selected in any
  // one of them, which makes it impossible to delete from a single dropdown.
  // Removing it from one dropdown therefore clears it from every other dropdown
  // that also offers it; roles exclusive to one department are left untouched.
  const pruneSharedRoleEverywhere = useCallback(
    (removedIds: number[]) => {
      if (!removedIds.length || !form) return
      const rm = new Set(removedIds)
      const removeOffered = (prev: Set<number>, optionIds: Set<number>) => {
        let changed = false
        const next = new Set(prev)
        rm.forEach((id) => {
          if (optionIds.has(id) && next.delete(id)) changed = true
        })
        return changed ? next : prev
      }
      const primaryOptionIds = new Set(primaryRoleOptions.map((r) => r.id))
      setPrimaryRoles((prev) => removeOffered(prev, primaryOptionIds))
      const ctxOptionIds = new Set(
        (form.assignable_roles_catalog[form.context.dept_id] ?? []).map((r) => r.id)
      )
      setCtxRoles((prev) => removeOffered(prev, ctxOptionIds))
      setAffRoleByDept((prev) => {
        let changed = false
        const next: Record<string, Set<number>> = {}
        for (const [deptKey, sel] of Object.entries(prev)) {
          const optionIds = new Set(
            (form.assignable_roles_catalog[deptKey] ?? []).map((r) => r.id)
          )
          const pruned = removeOffered(sel, optionIds)
          if (pruned !== sel) changed = true
          next[deptKey] = pruned
        }
        return changed ? next : prev
      })
    },
    [form, primaryRoleOptions]
  )

  const handleDeleteLocalMember = useCallback(() => {
    if (!member || !form) return
    bsConfirm({
      variant: "destructive",
      desc: t("bs:department.deleteLocalMemberConfirm"),
      okTxt: t("bs:department.deleteLocalMember"),
      onOk: async (close) => {
        const chk = await checkDepartmentMemberDeleteApi(deptId, member.user_id)
        if (chk?.has_assets) {
          const c = chk.counts
          notification.open({ type: "warning", title: String(t("prompt") ?? ''), description: String(t("bs:department.deleteLocalMemberBlocked", {
              k: c.knowledge_spaces,
              f: c.flows,
              a: c.assistants,
            }) ?? '') })
          close()
          return
        }
        await deleteDepartmentLocalMemberApi(deptId, member.user_id)
        notification.open({ type: "success", title: String(t("prompt") ?? ''), description: String(t("bs:department.deleteLocalMemberDone") ?? '') })
        onSaved()
        onClose()
        close()
      },
    })
  }, [deptId, form, member, onClose, onSaved, t])

  const lockedGroupIds = useMemo(
    () => new Set<number>(form?.locked_group_ids ?? []),
    [form]
  )

  const title = useMemo(() => {
    if (!form) return t("edit")
    if (form.edit_mode === "affiliate") return t("bs:department.memberEditTitleAffiliate")
    if (form.edit_mode === "synced_primary")
      return t("bs:department.memberEditTitleSynced")
    return t("bs:department.memberEditTitleLocal")
  }, [form, t])

  const handleSave = async () => {
    if (!member || !form || form.user.user_id !== member.user_id || savingRef.current) return false
    if (nicknameError) return false
    savingRef.current = true
    setSaving(true)
    try {
      if (form.edit_mode === "affiliate") {
        await applyDepartmentMemberEditApi(deptId, member.user_id, {
            ...(form.policy_editable !== false ? { context_role_ids: Array.from(ctxRoles) } : {}),
            ...(revokedRoleIds.size ? { revoke_role_ids: Array.from(revokedRoleIds) } : {}),
          })
      } else {
        const affiliate_roles = (form.affiliate_rows ?? []).filter((row) => row.policy_editable !== false).map((row) => ({
          dept_id: row.dept_id,
          role_ids: Array.from(affRoleByDept[row.dept_id] ?? new Set<number>()),
        }))
        const body: Parameters<typeof applyDepartmentMemberEditApi>[2] = {
          user_name: form.edit_mode === "local_primary" && userName !== form.user.user_name ? userName : undefined,
          primary_department_id:
            form.edit_mode === "local_primary" &&
            form.can_change_primary &&
            primaryDeptInternalId != null
              ? primaryDeptInternalId
              : undefined,
          group_ids: Array.from(groupSel).filter(
            (id) => !(form.locked_group_ids ?? []).includes(id)
          ),
          primary_role_ids: Array.from(primaryRoles),
          affiliate_roles,
          ...(revokedRoleIds.size ? { revoke_role_ids: Array.from(revokedRoleIds) } : {}),
        }
        await applyDepartmentMemberEditApi(deptId, member.user_id, body)
      }
      notification.open({ type: "success", title: String(t("prompt") ?? ''), description: String(t("bs:department.memberEditSaved") ?? '') })
      onSaved()
      onClose()
      return true
    } catch (error) {
      if (isApiError(error) && [10608, 10614].includes(error.status_code ?? 0)) setServerNicknameError(error.message)
      showApiError(error)
      return false
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }

  const handleSaveClick = () => {
    if (!revokedRoleIds.size) { void handleSave(); return }
    saveConfirmRef.current?.abort()
    const controller = new AbortController()
    saveConfirmRef.current = controller
    bsConfirm({
      variant: "destructive",
      signal: controller.signal,
      desc: t("bs:department.revokeAssignedRolesConfirm", {
        roles: (form?.assigned_roles ?? []).filter(role => revokedRoleIds.has(role.id)).map(role => role.role_name).join(", "),
      }),
      okTxt: t("save"),
      onOk: async close => { if (!controller.signal.aborted && await handleSave()) close() },
    })
  }

  const renderRoleMultiSelect = (
    options: { id: number; role_name: string }[],
    selected: Set<number>,
    onSelectionChange: (next: Set<number>) => void,
    ariaLabel: string
  ) => {
    if (!options.length) {
      return (
        <p className="text-sm text-muted-foreground">{t("bs:department.assignRolesEmptyHint")}</p>
      )
    }
    return (
      <Select
        {...selectLabels}
        disabled={saving}
        multiple
        showSearch
        className="mt-1 min-w-0 max-w-full"
        aria-label={ariaLabel}
        options={options
          .filter((r) => r.id != null)
          .map((r) => ({ label: r.role_name, value: String(r.id) }))}
        value={Array.from(selected).map(String)}
        onChange={(vals) => {
          const next = new Set(vals.map((id) => Number(id)))
          onSelectionChange(next)
          // Sync-delete a removed role from every other dropdown that offers it,
          // so shared/global roles can actually be removed instead of being
          // re-granted on save from another still-selected dropdown.
          const removed = Array.from(selected).filter((id) => !next.has(id))
          pruneSharedRoleEverywhere(removed)
        }}
        placeholder={t("bs:department.multiSelectRolesPlaceholder")}
      />
    )
  }

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v && !savingRef.current) onClose() }}>
      <DialogContent
        className="max-h-[90vh] min-w-0 overflow-y-auto sm:max-w-lg [&>div]:min-w-0"
        aria-describedby={undefined}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        {loading || !form ? (
          <LoadingState size="panel" label={t("bs:department.memberEditLoading")} className="py-10 text-center text-muted-foreground" />
        ) : (
          <div className="min-w-0 space-y-4 py-1">
            <div>
              <Label htmlFor="member-nickname">{t("accountIdentity.nickname")}</Label>
              <Input id="member-nickname" size="medium" value={userName} title={userName} disabled={saving ||
                  form.edit_mode === "affiliate" || form.edit_mode === "synced_primary"
                }
                onChange={event => updateIdentityInput(event.currentTarget, handleNicknameValue, (event.nativeEvent as InputEvent).isComposing)}
                onCompositionEnd={event => updateIdentityInput(event.currentTarget, handleNicknameValue)}
                status={nicknameError || serverNicknameError ? 'error' : 'default'} aria-invalid={Boolean(nicknameError || serverNicknameError)}
                aria-describedby="member-nickname-rule member-nickname-effect"
                suffix={<span className="text-caption text-text-3">{characterCount(userName)}/32</span>}
                className="mt-1" />
              <p id="member-nickname-rule" className={`mt-1 text-caption ${nicknameError || serverNicknameError ? 'text-danger' : 'text-text-3'}`} aria-live="polite">
                {serverNicknameError || t(nicknameError ? `accountIdentity.errors.${nicknameError}` : 'accountIdentity.nicknameRules')}
              </p>
              <p id="member-nickname-effect" className="mt-1 text-caption text-text-3">{t('accountIdentity.nicknameEffectAdmin')}</p>
            </div>
            <div>
              <Label htmlFor="member-account">{t("accountIdentity.account")}</Label>
              <Input id="member-account" size="medium" readOnly value={form.user.person_id || ''}
                title={form.user.person_id || ''} placeholder={t('accountIdentity.noAccount')} className="mt-1 bg-muted" />
              <p className="mt-1 text-caption text-text-3">{t('accountIdentity.accountPurpose')}</p>
            </div>

            {form.edit_mode !== "affiliate" && (
              <>
                <div>
                  <Label>{t("bs:department.userGroups")}</Label>
                  {form.manageable_groups.length === 0 ? (
                    <p className="mt-1 text-sm text-muted-foreground">
                      {t("bs:department.memberEditUserGroupsEmpty")}
                    </p>
                  ) : (
                    <Select
                      {...selectLabels}
                      disabled={saving}
                      multiple
                      showSearch
                      className="mt-1 min-w-0 max-w-full"
                      aria-label={t("bs:department.userGroups")}
                      options={form.manageable_groups
                        .filter((g) => g.id != null)
                        .map((g) => ({
                          label: g.group_name,
                          value: String(g.id),
                          // Locked groups cannot be toggled from the panel
                          disabled: lockedGroupIds.has(g.id),
                        }))}
                      value={Array.from(groupSel).map(String)}
                      onChange={(vals) => {
                        // Locked groups stay selected even if removed via a tag or clear
                        const next = new Set(vals.map((id) => Number(id)))
                        groupSel.forEach((id) => {
                          if (lockedGroupIds.has(id)) next.add(id)
                        })
                        setGroupSel(next)
                      }}
                      placeholder={t("bs:department.multiSelectUserGroupsPlaceholder")}
                    />
                  )}
                </div>
                {form.primary_department && (
                  <div>
                    <Label>{t("bs:department.primary")}</Label>
                    {form.can_change_primary && primaryDeptInternalId != null ? (
                      <TreeDepartmentSelect
                        className="mt-1 min-w-0 max-w-full"
                        disabled={saving}
                        modal={false}
                        value={primaryDeptInternalId}
                        onChange={handleUiRequest(handlePrimaryDeptChange)}
                        placeholder={t("bs:department.memberEditPrimaryPlaceholder")}
                      />
                    ) : (
                      <>
                        <SharedTooltipProvider delayDuration={300}><SharedTooltip  content={<><p className="break-words text-left text-xs">
                                {departmentDisplayName(form.primary_department, t("bs:department.defaultOrganization"))}
                              </p></>} side="bottom" ><div
                                className={cn(
                                  "mt-1 flex h-9 w-full min-w-0 cursor-default items-center rounded-md border border-input bg-muted px-3 py-1 text-sm text-foreground shadow-sm",
                                )}
                              >
                                <span className="min-w-0 flex-1 truncate">
                                  {departmentDisplayName(form.primary_department, t("bs:department.defaultOrganization"))}
                                </span>
                              </div></SharedTooltip></SharedTooltipProvider>
                        {form.edit_mode === 'synced_primary' && <p className="mt-1 text-xs text-muted-foreground">
                          {t("bs:department.memberEditPrimaryReadonly")}
                        </p>}
                      </>
                    )}
                  </div>
                )}
                {form.primary_department && (
                  <div>
                    <Label>{t("bs:department.roles")}</Label>
                    {renderRoleMultiSelect(
                      primaryRoleOptions,
                      primaryRoles,
                      setPrimaryRoles,
                      t("bs:department.roles")
                    )}
                  </div>
                )}
                {form.affiliate_rows.length > 0 && (
                  <div className="space-y-3">
                    <Label>{t("bs:department.memberEditAffiliateSection")}</Label>
                    {form.affiliate_rows.map((row) => (
                      <div key={row.dept_id} className="rounded border p-3">
                        <div className="mb-2 text-sm font-medium">{row.name}</div>
                        {row.policy_editable === false ? (
                          <p className="text-sm text-muted-foreground">{t("bs:department.foreignMembershipPolicyHint")}</p>
                        ) : renderRoleMultiSelect(
                          form.assignable_roles_catalog[row.dept_id] ?? [],
                          affRoleByDept[row.dept_id] ?? new Set(),
                          (next) =>
                            setAffRoleByDept((prev) => ({ ...prev, [row.dept_id]: next })),
                          `${row.name} ${t("bs:department.roles")}`
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}

            {form.assigned_roles?.some(role => !role.assignable) && (
              <div className="space-y-2">
                <Label>{t("bs:department.otherAssignedRoles")}</Label>
                <p className="text-sm text-muted-foreground">{t("bs:department.retainedRolesHint")}</p>
                {form.assigned_roles.filter(role => !role.assignable).map(role => (
                  <div key={role.id} className="flex items-center justify-between gap-2 rounded border p-3">
                    <div className="min-w-0 text-sm">
                      <p className="break-words">{role.role_name}</p>
                      <p className="text-xs text-muted-foreground">
                        {t(`bs:department.assignedRoleScope.${role.scope === "tenant" && !multiTenantEnabled ? "tenantSingle" : role.scope}`)}
                        {role.department_scoped && ` · ${t("bs:department.assignedRoleDepartmentScoped")}`}
                      </p>
                      <p className="text-xs text-muted-foreground" aria-live="polite">
                        {t(revokedRoleIds.has(role.id) ? "bs:department.assignedRolePendingRemoval" : "bs:department.assignedRoleNotAssignable")}
                      </p>
                      {!role.revocable && <p className="text-xs text-muted-foreground">{t("bs:department.assignedRoleRevokeReadonly")}</p>}
                    </div>
                    {role.revocable && form.policy_editable !== false && (
                      <Button type="button" size="small" variant="text" color={revokedRoleIds.has(role.id) ? "default" : "danger"}
                        disabled={saving} onClick={() => setRevokedRoleIds(prev => {
                          const next = new Set(prev)
                          if (next.has(role.id)) next.delete(role.id); else next.add(role.id)
                          return next
                        })}>
                        {t(revokedRoleIds.has(role.id) ? "bs:department.undoAssignedRoleRemoval" : "bs:department.removeAssignedRole")}
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            )}
            <p className="text-sm text-muted-foreground">{t(multiTenantEnabled ? "bs:department.personRoleBindingHint" : "bs:department.personRoleBindingHintSingle")}</p>
            {form.edit_mode === "affiliate" && form.policy_editable === false && (
              <p className="text-sm text-muted-foreground">{t("bs:department.foreignMembershipPolicyHint")}</p>
            )}
            {form.edit_mode === "affiliate" && form.policy_editable !== false && (
              <div>
                <Label>{t("bs:department.roles")}</Label>
                {renderRoleMultiSelect(
                  form.assignable_roles_catalog[form.context.dept_id] ?? [],
                  ctxRoles,
                  setCtxRoles,
                  t("bs:department.roles")
                )}
              </div>
            )}
          </div>
        )}
        <DialogFooter className="flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            {form?.edit_mode === "local_primary" && !isSuperMember && (
              <Button type="button" variant="solid" disabled={saving || loading} onClick={() => handleDeleteLocalMember()} color="danger">
                {t("bs:department.deleteLocalMember")}
              </Button>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outlined" onClick={onClose} disabled={saving} color="default">
              {t("cancel")}
            </Button>
            <Button onClick={handleSaveClick} loading={saving} disabled={saving || loading || !form || form.user.user_id !== member?.user_id || (form.edit_mode === "affiliate" && form.policy_editable === false)}>
              {t("save")}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
