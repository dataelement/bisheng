import { PlusIcon, SearchIcon } from "@/components/bs-icons"
import DepartmentUsersSelect, { DepartmentUserOption } from "@/components/bs-comp/selectComponent/DepartmentUsersSelect"
import { Button } from "@/components/bs-ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog"
import { Input } from "@/components/bs-ui/input"
import { Switch } from "@/components/bs-ui/switch"
import { toast } from "@/components/bs-ui/toast/use-toast"
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm"
import {
  createDeveloperTokenApi,
  deleteDeveloperTokenApi,
  DeveloperTokenDetail,
  DeveloperTokenFileSyncRule,
  DeveloperTokenPayload,
  DeveloperTokenRecord,
  DeveloperTokenRouteRule,
  getDeveloperTokenDetailApi,
  listDeveloperTokensApi,
  updateDeveloperTokenApi,
  viewDeveloperTokenSecretApi,
} from "@/controllers/API/developerToken"
import { userContext } from "@/contexts/userContext"
import type { ClipboardEvent, CompositionEvent, FormEvent, KeyboardEvent } from "react"
import { useContext, useEffect, useMemo, useState } from "react"
import { useTranslation } from "react-i18next"
import {
  findInvalidIpWhitelistRule,
  isRateLimitControlKey,
  isRateLimitInputAllowed,
  isRateLimitValueValid,
  parseLimit,
  sanitizeRateLimitInput,
} from "./developerTokenValidation"
import DeveloperTokenRouteAllowlist from "./DeveloperTokenRouteAllowlist"
import { findInvalidDeveloperTokenRouteRule, normalizeDeveloperTokenRouteWhitelist } from "./developerTokenRouteValidation"
import DeveloperTokenFileSyncRuleEditor from "./DeveloperTokenFileSyncRule"
import {
  findInvalidFileSyncRule,
  fileSyncRuleForSave,
} from "./developerTokenFileSyncRuleValidation"
import DeveloperTokenGlobalSettings from "./DeveloperTokenGlobalSettings"
import { DeveloperTokenAutomotiveSheetSync } from "./DeveloperTokenAutomotiveSheetSync"
import DeveloperTokenSyncRecordsDialog from "./DeveloperTokenSyncRecordsDialog"
import DeveloperTokenTable from "./DeveloperTokenTable"
import useDeveloperTokenFileSyncOptions from "./useDeveloperTokenFileSyncOptions"
import { resolveDepartmentUserTenantId } from "./developerTokenBinding"

const PAGE_SIZE = 20

interface TokenFormState {
  id?: number
  name: string
  user: DepartmentUserOption[]
  knowledge_uploader: DepartmentUserOption[]
  binding_changed: boolean
  enabled: boolean
  override_ip_whitelist: boolean
  ip_whitelist: string
  override_rate_limit: boolean
  rate_limit_per_minute: string
  route_whitelist: DeveloperTokenRouteRule[]
  tenant_id: number | null
  file_sync_rule: DeveloperTokenFileSyncRule | null
  file_sync_target_display: DeveloperTokenDetail["file_sync_target_display"]
}

function toForm(row?: DeveloperTokenDetail): TokenFormState {
  return {
    id: row?.id,
    name: row?.name || "",
    user: row?.user_id ? [{
      label: row.user_name || String(row.user_id),
      value: Number(row.user_id),
      tenant_id: row.tenant_id,
    }] : [],
    knowledge_uploader: row?.knowledge_uploader_user_id
      ? [{
          label: row.knowledge_uploader_user_name || String(row.knowledge_uploader_user_id),
          value: Number(row.knowledge_uploader_user_id),
          tenant_id: row.tenant_id,
        }]
      : [],
    binding_changed: false,
    enabled: row?.enabled ?? true,
    override_ip_whitelist: row?.override_ip_whitelist ?? false,
    ip_whitelist: row?.ip_whitelist || "",
    override_rate_limit: row?.override_rate_limit ?? false,
    rate_limit_per_minute: row?.rate_limit_per_minute != null ? String(row.rate_limit_per_minute) : "",
    route_whitelist: row?.route_whitelist || [],
    tenant_id: row?.tenant_id ?? null,
    file_sync_rule: row?.file_sync_rule ?? null,
    file_sync_target_display: row?.file_sync_target_display ?? null,
  }
}

function asPayload(form: TokenFormState): DeveloperTokenPayload {
  const uploaderId = form.knowledge_uploader[0]?.value
  const payload: DeveloperTokenPayload = {
    name: form.name.trim(),
    enabled: form.enabled,
    override_ip_whitelist: form.override_ip_whitelist,
    ip_whitelist: form.ip_whitelist,
    override_rate_limit: form.override_rate_limit,
    rate_limit_per_minute: parseLimit(form.rate_limit_per_minute),
    route_whitelist: normalizeDeveloperTokenRouteWhitelist(form.route_whitelist),
    file_sync_rule: fileSyncRuleForSave(form.file_sync_rule),
    knowledge_uploader_user_id: uploaderId ?? null,
  }
  if (!form.id || form.binding_changed) {
    const selected = form.user[0]
    payload.user_id = selected?.value
    payload.department_id = selected?.department_id
    payload.dept_id = selected?.dept_id
  }
  return payload
}

function hasSelectedBindingContext(form: TokenFormState): boolean {
  const selected = form.user[0]
  return Boolean(selected && (selected.department_id != null || selected.dept_id))
}

export default function DeveloperToken() {
  const { t } = useTranslation()
  const { user } = useContext(userContext)
  const isSuperAdmin = user?.role === "admin"

  const [rows, setRows] = useState<DeveloperTokenRecord[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState("")
  const [loading, setLoading] = useState(false)
  const [formOpen, setFormOpen] = useState(false)
  const [form, setForm] = useState<TokenFormState>(() => toForm())
  const [saving, setSaving] = useState(false)
  const [secretOpen, setSecretOpen] = useState(false)
  const [secret, setSecret] = useState("")
  const [syncRecordsToken, setSyncRecordsToken] = useState<DeveloperTokenRecord | null>(null)
  const boundUserId = form.user[0]?.value ?? null
  const {
    options: fileSyncOptions,
    loading: fileSyncOptionsLoading,
    error: fileSyncOptionsError,
    searchSpaces: handleSearchFileSyncSpaces,
  } = useDeveloperTokenFileSyncOptions({
    active: formOpen,
    tenantId: form.tenant_id,
    userId: boundUserId,
  })

  const maxPage = useMemo(() => Math.max(1, Math.ceil(total / PAGE_SIZE)), [total])

  const loadList = async (nextPage = page) => {
    setLoading(true)
    try {
      const result = await listDeveloperTokensApi({
        page: nextPage,
        limit: PAGE_SIZE,
        keyword: keyword.trim() || undefined,
      })
      setRows(result.data)
      setTotal(result.total)
      setPage(nextPage)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadList(1)
  }, [])

  const handleOpenCreate = () => {
    setForm(toForm())
    setFormOpen(true)
  }

  const handleOpenEdit = async (row: DeveloperTokenRecord) => {
    const detail = await getDeveloperTokenDetailApi(row.id)
    setForm(toForm(detail))
    setFormOpen(true)
  }

  const handleBindingChange = (value: DepartmentUserOption[]) => {
    const selected = value[0]
    const selectedTenantId = resolveDepartmentUserTenantId(
      selected,
      Number(user?.tenant_id ?? user?.leaf_tenant_id) || null,
    )
    const bindingChanged = selectedTenantId !== form.tenant_id
      || selected?.value !== form.user[0]?.value
    setForm({
      ...form,
      user: value,
      binding_changed: true,
      tenant_id: selectedTenantId,
      knowledge_uploader: bindingChanged ? [] : form.knowledge_uploader,
      file_sync_rule: bindingChanged ? null : form.file_sync_rule,
      file_sync_target_display: bindingChanged ? null : form.file_sync_target_display,
    })
  }

  const fileSyncSummaryLabels = {
    notConfigured: t("system.developerToken.fileSync.summary.notConfigured"),
    businessDomain: t("system.developerToken.fileSync.summary.businessDomain"),
    targetSpace: t("system.developerToken.fileSync.summary.targetSpace"),
    targetFolder: t("system.developerToken.fileSync.summary.targetFolder"),
    dynamicDepartment: t("system.developerToken.fileSync.summary.dynamicDepartment"),
    dynamicResponsiblePerson: t("system.developerToken.fileSync.summary.dynamicResponsiblePerson"),
    libraryClinic: t("system.developerToken.fileSync.summary.libraryClinic"),
    libraryDepartment: t("system.developerToken.fileSync.summary.libraryDepartment"),
    folderNone: t("system.developerToken.fileSync.summary.folderNone"),
    folderDynamicDepartmentName: t("system.developerToken.fileSync.summary.folderDynamicDepartmentName"),
    folderDynamicCallerMainDepartmentName: t("system.developerToken.fileSync.summary.folderDynamicCallerMainDepartmentName"),
    root: t("system.developerToken.fileSync.targetTree.root"),
    stale: t("system.developerToken.fileSync.targetTree.stale"),
  }

  const showRateLimitError = () => {
    toast({
      title: t("prompt"),
      variant: "error",
      description: t("system.developerToken.rateLimitIntegerError"),
    })
  }

  const showIpWhitelistError = (rule: string) => {
    toast({
      title: t("prompt"),
      variant: "error",
      description: t("system.developerToken.ipWhitelistInvalidError", { rule }),
    })
  }

  const handleRateLimitChange = (value: string, onAccepted: (nextValue: string) => void) => {
    if (!isRateLimitInputAllowed(value)) {
      onAccepted(sanitizeRateLimitInput(value))
      showRateLimitError()
      return
    }
    onAccepted(value)
  }

  const handleRateLimitKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (isRateLimitControlKey(event.key) || event.metaKey || event.ctrlKey || event.altKey) {
      return
    }
    if (!/^\d$/.test(event.key)) {
      event.preventDefault()
    }
  }

  const handleRateLimitBeforeInput = (event: FormEvent<HTMLInputElement>) => {
    const nativeEvent = event.nativeEvent as InputEvent
    if (nativeEvent.data && !isRateLimitInputAllowed(nativeEvent.data)) {
      event.preventDefault()
    }
  }

  const handleRateLimitPaste = (event: ClipboardEvent<HTMLInputElement>) => {
    const value = event.clipboardData.getData("text")
    if (!isRateLimitInputAllowed(value)) {
      event.preventDefault()
      showRateLimitError()
    }
  }

  const handleRateLimitCompositionEnd = (
    event: CompositionEvent<HTMLInputElement>,
    onAccepted: (nextValue: string) => void
  ) => {
    const value = event.currentTarget.value
    if (isRateLimitInputAllowed(value)) return
    const sanitized = sanitizeRateLimitInput(value)
    event.currentTarget.value = sanitized
    onAccepted(sanitized)
    showRateLimitError()
  }

  const handleSave = async () => {
    const needsBindingContext = !form.id || form.binding_changed
    if (!form.name.trim() || form.user.length === 0 || (needsBindingContext && !hasSelectedBindingContext(form))) {
      toast({
        title: t("prompt"),
        variant: "error",
        description: t("system.developerToken.requiredError"),
      })
      return
    }
    if (!isRateLimitValueValid(form.rate_limit_per_minute)) {
      showRateLimitError()
      return
    }
    const invalidIpRule = findInvalidIpWhitelistRule(form.ip_whitelist)
    if (invalidIpRule) {
      showIpWhitelistError(invalidIpRule)
      return
    }
    const invalidRouteRule = findInvalidDeveloperTokenRouteRule(form.route_whitelist)
    if (invalidRouteRule) {
      toast({
        title: t("prompt"),
        variant: "error",
        description: t("system.developerToken.routeRules.invalidError", { index: invalidRouteRule.index + 1 }),
      })
      return
    }
    if (form.file_sync_rule) {
      if (fileSyncOptionsLoading || fileSyncOptionsError || !fileSyncOptions) {
        toast({
          title: t("prompt"),
          variant: "error",
          description: t("system.developerToken.fileSync.optionsRequiredError"),
        })
        return
      }
      const invalidFileSyncRule = findInvalidFileSyncRule(
        form.file_sync_rule,
        fileSyncOptions,
        form.file_sync_target_display,
      )
      if (invalidFileSyncRule) {
        toast({
          title: t("prompt"),
          variant: "error",
          description: invalidFileSyncRule.reason === "unbound"
            ? t("system.developerToken.fileSync.domainSpaceUnboundError")
            : t("system.developerToken.fileSync.invalidError", {
              field: t(`system.developerToken.fileSync.errorFields.${invalidFileSyncRule.field}`),
            }),
        })
        return
      }
    }
    setSaving(true)
    try {
      if (form.id) {
        await updateDeveloperTokenApi(form.id, asPayload(form))
      } else {
        const result = await createDeveloperTokenApi(asPayload(form))
        setSecret(result.plaintext_token)
        setSecretOpen(true)
      }
      setFormOpen(false)
      await loadList(1)
      toast({
        title: t("prompt"),
        variant: "success",
        description: t("system.developerToken.saved"),
      })
    } finally {
      setSaving(false)
    }
  }

  const handleDelete = (row: DeveloperTokenRecord) => {
    bsConfirm({
      desc: t("system.developerToken.deleteConfirm", { name: row.name }),
      onOk: async (close) => {
        await deleteDeveloperTokenApi(row.id)
        close()
        await loadList(page)
      },
    })
  }

  const handleViewSecret = async (row: DeveloperTokenRecord) => {
    const result = await viewDeveloperTokenSecretApi(row.id)
    setSecret(result.plaintext_token)
    setSecretOpen(true)
  }

  return (
    <div className="flex h-full min-h-0 flex-col gap-4 overflow-auto p-4">
      {isSuperAdmin && <DeveloperTokenGlobalSettings />}
      <DeveloperTokenAutomotiveSheetSync />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-72 items-center gap-2">
          <div className="relative w-72">
            <SearchIcon className="absolute left-2 top-2 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-8"
              placeholder={t("system.developerToken.searchPlaceholder")}
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") loadList(1)
              }}
            />
          </div>
          <Button variant="outline" onClick={() => loadList(1)}>
            {t("system.developerToken.search")}
          </Button>
        </div>
        <Button onClick={handleOpenCreate}>
          <PlusIcon className="mr-1 h-4 w-4 text-primary" />
          {t("system.developerToken.create")}
        </Button>
      </div>

      <DeveloperTokenTable
        rows={rows}
        loading={loading}
        fileSyncSummaryLabels={fileSyncSummaryLabels}
        onEdit={handleOpenEdit}
        onSyncRecords={setSyncRecordsToken}
        onViewSecret={handleViewSecret}
        onDelete={handleDelete}
      />

      <DeveloperTokenSyncRecordsDialog
        token={syncRecordsToken}
        open={Boolean(syncRecordsToken)}
        onOpenChange={(open) => {
          if (!open) setSyncRecordsToken(null)
        }}
      />

      {total > 0 && (
        <div className="flex items-center justify-between text-sm text-muted-foreground">
          <span>{t("system.developerToken.total", { total, page, maxPage })}</span>
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={page <= 1 || loading}
              onClick={() => loadList(page - 1)}
            >
              {t("system.developerToken.prev")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={page >= maxPage || loading}
              onClick={() => loadList(page + 1)}
            >
              {t("system.developerToken.next")}
            </Button>
          </div>
        </div>
      )}

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="max-h-[90vh] max-w-3xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              {form.id ? t("system.developerToken.edit") : t("system.developerToken.create")}
            </DialogTitle>
          </DialogHeader>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="space-y-1 text-sm">
              <span>{t("system.developerToken.fields.name")}</span>
              <Input value={form.name} placeholder={t("system.developerToken.namePlaceholder")} onChange={(event) => setForm({ ...form, name: event.target.value })} />
            </label>
            <div className="space-y-1 text-sm">
              <span>{t("system.developerToken.fields.user")}</span>
              <DepartmentUsersSelect
                multiple={false}
                value={form.user}
                onChange={handleBindingChange}
                placeholder={t("system.developerToken.selectUser")}
                searchPlaceholder={t("system.developerToken.searchUser")}
              />
              {form.user[0]?.department_path && (
                <div className="text-xs text-muted-foreground">{form.user[0].department_path}</div>
              )}
            </div>
            <div className="space-y-1 text-sm md:col-span-2">
              <span>{t("system.developerToken.fields.knowledgeUploader")}</span>
              <DepartmentUsersSelect
                multiple={false}
                value={form.knowledge_uploader}
                onChange={(value) => setForm({ ...form, knowledge_uploader: value })}
                placeholder={t("system.developerToken.selectKnowledgeUploader")}
                searchPlaceholder={t("system.developerToken.searchKnowledgeUploader")}
              />
              {form.knowledge_uploader[0]?.department_path && (
                <div className="text-xs text-muted-foreground">{form.knowledge_uploader[0].department_path}</div>
              )}
            </div>
            <label className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
              <span>{t("system.developerToken.fields.enabled")}</span>
              <Switch checked={form.enabled} onCheckedChange={(value) => setForm({ ...form, enabled: value })} />
            </label>
            <label className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
              <span>{t("system.developerToken.fields.overrideIp")}</span>
              <Switch
                checked={form.override_ip_whitelist}
                onCheckedChange={(value) => setForm({ ...form, override_ip_whitelist: value })}
              />
            </label>
            <label className="flex items-center justify-between rounded-md border px-3 py-2 text-sm">
              <span>{t("system.developerToken.fields.overrideRate")}</span>
              <Switch
                checked={form.override_rate_limit}
                onCheckedChange={(value) => setForm({ ...form, override_rate_limit: value })}
              />
            </label>
            <label className="space-y-1 text-sm md:col-span-2">
              <span>{t("system.developerToken.fields.ipWhitelist")}</span>
              <textarea
                className="min-h-24 w-full rounded-md border bg-search-input px-3 py-2 text-sm outline-none focus:ring-1 focus:ring-ring"
                value={form.ip_whitelist}
                onChange={(event) => setForm({ ...form, ip_whitelist: event.target.value })}
                placeholder={t("system.developerToken.ipWhitelistPlaceholder")}
              />
              <div className="text-xs text-muted-foreground">
                {t("system.developerToken.ipWhitelistHelp")}
              </div>
            </label>
            <label className="space-y-1 text-sm">
              <span>{t("system.developerToken.fields.rateLimit")}</span>
              <Input
                type="text"
                inputMode="numeric"
                pattern="[0-9]*"
                placeholder={t("system.developerToken.rateLimitPlaceholder")}
                value={form.rate_limit_per_minute}
                onBeforeInput={handleRateLimitBeforeInput}
                onKeyDown={handleRateLimitKeyDown}
                onPaste={handleRateLimitPaste}
                onCompositionEnd={(event) => handleRateLimitCompositionEnd(
                  event,
                  (value) => setForm({ ...form, rate_limit_per_minute: value })
                )}
                onChange={(event) => handleRateLimitChange(
                  event.target.value,
                  (value) => setForm({ ...form, rate_limit_per_minute: value })
                )}
              />
            </label>
            <DeveloperTokenRouteAllowlist
              value={form.route_whitelist}
              onChange={(route_whitelist) => setForm({ ...form, route_whitelist })}
            />
            <DeveloperTokenFileSyncRuleEditor
              value={form.file_sync_rule}
              onChange={(file_sync_rule) => setForm({ ...form, file_sync_rule })}
              options={fileSyncOptions}
              loading={fileSyncOptionsLoading}
              error={fileSyncOptionsError}
              onSearchSpaces={handleSearchFileSyncSpaces}
              targetDisplay={form.file_sync_target_display}
              boundUserId={boundUserId}
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setFormOpen(false)}>
              {t("cancel")}
            </Button>
            <Button disabled={saving} onClick={handleSave}>
              {t("confirmButton")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={secretOpen} onOpenChange={setSecretOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("system.developerToken.secretTitle")}</DialogTitle>
          </DialogHeader>
          <div className="rounded-md border bg-muted/40 p-3 font-mono text-sm break-all">
            {secret}
          </div>
          <DialogFooter>
            <Button onClick={() => setSecretOpen(false)}>{t("confirmButton")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
