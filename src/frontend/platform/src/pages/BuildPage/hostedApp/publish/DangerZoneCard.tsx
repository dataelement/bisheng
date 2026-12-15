import { confirmAsync } from "../../useHostedAppActions"
import { deleteMarketWorkbench } from "@/controllers/API/dshWorkbenches"
import { showApiError } from "@/controllers/request"
import { notification } from "@bisheng/ui"
import { useState } from "react"
import { WORKBENCH_TABLE_PATH, type CloudWorkbenchContext } from "../cloudWorkbench"
import { Button } from "@bisheng/ui"
import type { HostedAppDetail } from "@/controllers/API/hostedApp"
import { appActionState } from "../appActions"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"
import { useHostedAppActions } from "../../useHostedAppActions"
import { isDeleteBlockedByState } from "../types"
import { Panel } from "./Panel"

interface DangerZoneCardProps {
  app: HostedAppDetail
  /** F007: a cloud workbench is deleted as an enterprise workbench (after it is disabled). */
  cloudWorkbench?: CloudWorkbenchContext
}

export function DangerZoneCard({ app, cloudWorkbench }: DangerZoneCardProps) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState(false)
  const { deleteApp } = useHostedAppActions({
    onChanged: (kind, result) => {
      // A deleted application has no detail page left to stand on; anything
      // else (a refusal, a lost race) keeps the user here to see the toast.
      if (kind === "delete" && result && result.ok !== false) {
        navigate("/build/apps")
      }
    },
  })

  const blocked = cloudWorkbench ? !cloudWorkbench.workbench.disabled : isDeleteBlockedByState(app.state)

  if (!appActionState(app.allowed_actions).delete) return null

  const handleDelete = async () => {
    if (blocked) return
    if (!cloudWorkbench) {
      await deleteApp({ appId: app.app_id, name: app.name, state: app.state })
      return
    }
    const confirmed = await confirmAsync({
      title: t("hostedApp.cloudWorkbench.deleteTitle"),
      desc: t("hostedApp.cloudWorkbench.deleteConfirm", { name: cloudWorkbench.workbench.display_name }),
      okTxt: t("hostedApp.dangerZone.delete"),
    })
    if (!confirmed || deleting) return
    setDeleting(true)
    try {
      await deleteMarketWorkbench(cloudWorkbench.workbench.id, cloudWorkbench.workbench.revision, cloudWorkbench.tenant)
      notification.open({ title: t("prompt"), type: "success", description: t("hostedApp.cloudWorkbench.deleted") })
      navigate(WORKBENCH_TABLE_PATH)
    } catch (failure) {
      showApiError(failure)
    } finally {
      setDeleting(false)
    }
  }

  return (
    <Panel
      tone="danger"
      title={t("hostedApp.dangerZone.title")}
      description={
        <>
          {cloudWorkbench ? t("hostedApp.cloudWorkbench.deleteDesc") : t("hostedApp.dangerZone.deleteDesc")}
          {blocked && (
            <span className="mt-1 block">
              {cloudWorkbench ? t("hostedApp.cloudWorkbench.blockedByEnabled") : t("hostedApp.dangerZone.blockedByOnline")}
            </span>
          )}
        </>
      }
      actions={
        <Button
          variant="destructive"
          size="sm"
          disabled={blocked || deleting}
          onClick={handleDelete}
        >
          {t("hostedApp.dangerZone.delete")}
        </Button>
      }
    />
  )
}
