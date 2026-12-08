import { Alert, Button, Checkbox, Input, notification } from '@bisheng/ui';

import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/bs-ui/dialog"

import { Label } from "@/components/bs-ui/label"
import DepartmentUsersSelect, {
  type DepartmentUserOption,
} from "@/components/bs-comp/selectComponent/DepartmentUsersSelect"

import { setTenantScope } from "@/controllers/API/admin"
import { mountTenantApi, type MountTenantResult } from "@/controllers/API/department"
import { listRootLLMServers } from "@/controllers/API/llm"
import { grantTenantAdminApi } from "@/controllers/API/tenant"
import { showApiError } from "@/controllers/request"
import { SETTINGS_SECTION_LABELS } from "@/pages/ModelPage/manage/SharingImpactDialog"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

// System model settings page tab for each settings key.
const SETTINGS_TABS: Record<string, string> = {
  linsight_llm: "workbench",
  knowledge_llm: "knowledge",
  assistant_llm: "assis",
  evaluation_llm: "evaluation",
  workflow_llm: "workflow",
}

interface MountTenantDialogProps {
  deptId: number
  deptName: string
  onMounted: () => void
  onClose: () => void
}

export function MountTenantDialog({
  deptId,
  deptName,
  onMounted,
  onClose,
}: MountTenantDialogProps) {
  const { t } = useTranslation(["bs", "model"])
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [tenantName, setTenantName] = useState(deptName)
  const [selectedAdmins, setSelectedAdmins] = useState<DepartmentUserOption[]>([])
  // Kept when the mount fails, so a retry sends the same providers.
  const [serverIds, setServerIds] = useState<number[]>([])
  const [loading, setLoading] = useState(false)
  const providers = useQuery({ queryKey: ["mount-root-providers"], queryFn: listRootLLMServers, retry: false })

  const handleToggleServer = (id: number, checked: boolean) =>
    setServerIds((ids) => (checked ? [...ids.filter((item) => item !== id), id] : ids.filter((item) => item !== id)))

  // Open the new tenant's system model settings on the first section that needs filling.
  const handleOpenSettings = async (tenantId: number, key: string) => {
    await setTenantScope(tenantId)
    queryClient.clear()
    navigate(`/model/management?systemModel=${SETTINGS_TABS[key] ?? "workbench"}`)
  }

  const notifyPending = (mounted: MountTenantResult) => {
    const pending = mounted.model_settings_pending ?? []
    if (!pending.length) return
    notification.open({
      type: "warning",
      title: String(t("bs:tenant.modelSettingsPendingTitle")),
      description: String(t("bs:tenant.modelSettingsPending", {
        sections: pending.map((item) => t(SETTINGS_SECTION_LABELS[item.key] ?? item.key, { ns: "model" })).join(t("model.sharingImpactSeparator", { ns: "model" })),
      })),
      duration: 0,
      actions: [{
        label: String(t("bs:tenant.modelSettingsPendingAction")),
        onClick: () => void handleOpenSettings(mounted.id, pending[0].key).catch(showApiError),
      }],
    })
  }

  const canSubmit =
    tenantName.trim().length > 0 &&
    selectedAdmins.length > 0 &&
    !loading

  const handleSubmit = async () => {
        if ((String((tenantName) ?? '').length > 128)) return;

    if (!canSubmit) return
    setLoading(true)
    try {
      const mounted = await mountTenantApi(deptId, {
          tenant_name: tenantName.trim(),
          shared_server_ids: serverIds,
        })
      if (!mounted) return

      // Grant admin role to each selected user. Failures are surfaced but the
      // tenant remains mounted — operator can finish admin assignment in
      // TenantUserDialog afterward.
      const failed: string[] = []
      for (const admin of selectedAdmins) {
        const userId = Number(admin.value)
        try {
          await grantTenantAdminApi(mounted.id, userId)
        } catch {
          failed.push(admin.label || `#${userId}`)
        }
      }

      if (failed.length === 0) {
        notification.open({ type: "success", title: String(t("bs:tenant.mountSuccess") ?? ''), description: "" })
      } else {
        notification.open({ type: "warning", title: String(t("bs:tenant.mountSuccess") ?? ''), description: String(t("bs:tenant.adminGrantPartial", {
            names: failed.join(", "),
          }) ?? '') })
      }
      notifyPending(mounted)
      onMounted()
    } catch (error) {
      showApiError(error)
    } finally {
      setLoading(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-[560px]">
        <DialogHeader>
          <DialogTitle>
            {t("bs:tenant.mountTitle")}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <Alert
            type="warning"
            className="[&_p]:line-clamp-none"
            description={t("bs:tenant.mountHint")}
          />

          <div>
            <Label className="text-sm">
              {t("bs:tenant.mountDeptLabel")}
            </Label>
            <div className="mt-1 rounded border bg-muted px-3 py-2 text-sm">
              {deptName}
              <span className="ml-2 text-xs text-muted-foreground">#{deptId}</span>
            </div>
          </div>

          <div>
            <Label htmlFor="tenant_name" className="text-sm">
              {t("bs:tenant.name")}{" "}
              <span className="text-red-500">*</span>
            </Label>
            <Input id="tenant_name" value={tenantName} onChange={(e) => setTenantName(e.target.value)} maxLength={128} className={"mt-1"} showCount />
          </div>

          <div>
            <Label className="text-sm">
              {t("bs:tenant.initialAdmin")}{" "}
              <span className="text-red-500">*</span>
            </Label>
            <div className="mt-1">
              <DepartmentUsersSelect
                multiple
                value={selectedAdmins}
                onChange={setSelectedAdmins}
                rootDeptId={deptId}
                placeholder={t("bs:tenant.initialAdminPlaceholder")}
                searchPlaceholder={t("bs:tenant.searchUser")}
                emptyMessage={t("bs:tenant.initialAdminEmptySubtree")}
              />
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              {t("bs:tenant.initialAdminSubtreeHint")}
            </p>
            {selectedAdmins.length === 0 && (
              <p className="mt-1 text-xs text-muted-foreground">
                {t("bs:tenant.initialAdminRequired")}
              </p>
            )}
          </div>

          <div>
            <Label className="text-sm">{t("bs:tenant.mountProviders")}</Label>
            <div className="mt-1 max-h-40 space-y-2 overflow-auto rounded border p-3">
              {providers.isError && (
                <Button variant="link" size="small" onClick={() => void providers.refetch()}>
                  {t("bs:tenant.mountProvidersLoadFailed")}
                </Button>
              )}
              {providers.isSuccess && !providers.data.length && (
                <p className="text-sm text-muted-foreground">{t("bs:tenant.mountProvidersEmpty")}</p>
              )}
              {providers.data?.map((server) => (
                <label key={server.id} className="flex items-center gap-2 text-sm">
                  <Checkbox
                    disabled={loading}
                    checked={serverIds.includes(server.id)}
                    onCheckedChange={(checked) => handleToggleServer(server.id, checked === true)}
                  />
                  {server.name}
                </label>
              ))}
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{t("bs:tenant.mountProvidersHint")}</p>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outlined" onClick={onClose} disabled={loading} color="default">
            {t("cancel")}
          </Button>
          <Button onClick={handleSubmit} disabled={((String((tenantName) ?? '').length > 128)) || (!canSubmit)}>
            {loading
              ? t("bs:tenant.mounting")
              : t("bs:tenant.mountConfirm")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
