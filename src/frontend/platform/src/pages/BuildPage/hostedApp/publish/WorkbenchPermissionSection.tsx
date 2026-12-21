/**
 * F007 — 「使用权限」 of a cloud workbench. The service's own visibility scope is
 * closed for this kind (plan v1.4 §4.4): who may use the workbench is decided once,
 * on the enterprise workbench, through the same dialog the workbench table opens.
 */
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog"
import type { HostedAppBoundWorkbench } from "@/controllers/API/hostedApp"
import { Button } from "@bisheng/ui"
import { useState } from "react"
import { useTranslation } from "react-i18next"
import { SubSection } from "./Panel"

interface WorkbenchPermissionSectionProps {
  workbench: HostedAppBoundWorkbench
}

export function WorkbenchPermissionSection({ workbench }: WorkbenchPermissionSectionProps) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  return (
    <SubSection
      label={t("hostedApp.cloudWorkbench.permissionTitle")}
      data-testid="cloud-workbench-permission"
      actions={
        <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
          {t("hostedApp.cloudWorkbench.permissionConfigure")}
        </Button>
      }
    >
      <p className="text-sm text-muted-foreground">{t("hostedApp.cloudWorkbench.permissionHint")}</p>
      {open && (
        <PermissionDialog
          open={open}
          onOpenChange={setOpen}
          resourceType="dsh_market_workbench"
          resourceId={workbench.id}
          resourceName={workbench.display_name}
          allowAllMembers
        />
      )}
    </SubSection>
  )
}
