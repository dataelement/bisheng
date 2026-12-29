/**
 * F007 — 「工作台包」: the enterprise workbench record a cloud workbench's service is
 * bound to. The package is what employees install in the Desktop; the service page
 * otherwise never mentions it.
 */
import type { HostedAppBoundWorkbench } from "@/controllers/API/hostedApp"
import { useTranslation } from "react-i18next"
import { Field, formatTimestamp, SubSection } from "./Panel"

interface WorkbenchPackageCardProps {
  workbench: HostedAppBoundWorkbench
}

const ZONED = /(?:Z|[+-]\d{2}:\d{2})$/

export function WorkbenchPackageCard({ workbench }: WorkbenchPackageCardProps) {
  const { t } = useTranslation(["bs", "dshMarket"])
  const who = workbench.publisher_name || (workbench.publisher_user_id ? `#${workbench.publisher_user_id}` : "")
  const source = workbench.source === "cloud"
    ? t("hostedApp.cloudWorkbench.sourcePublished", { who })
    : t("hostedApp.cloudWorkbench.sourceImported")
  const updated = workbench.updated_at
    ? formatTimestamp(ZONED.test(workbench.updated_at) ? workbench.updated_at : `${workbench.updated_at}Z`)
    : "—"
  return (
    <SubSection label={t("hostedApp.cloudWorkbench.packageTitle")} data-testid="cloud-workbench-package">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">
        <Field label={t("hostedApp.cloudWorkbench.packageName")}>
          <code className="break-all font-mono text-sm">{workbench.package_name}</code>
        </Field>
        <Field label={t("hostedApp.cloudWorkbench.identity")}>
          <span className="break-all">{workbench.workbench_key || workbench.legacy_id || "—"}</span>
        </Field>
        <Field label={t("hostedApp.cloudWorkbench.version")}>{workbench.current_version?.version || "—"}</Field>
        <Field label={t("hostedApp.cloudWorkbench.source")}>{source}</Field>
        <Field label={t("hostedApp.cloudWorkbench.updated")}>{updated}</Field>
        <Field label={t("dshMarket:starCount")}><span className="tabular-nums">{workbench.star_count ?? "—"}</span></Field>
        <Field label={t("dshMarket:downloadCount")}><span className="tabular-nums">{workbench.download_count ?? "—"}</span></Field>
      </dl>
    </SubSection>
  )
}
