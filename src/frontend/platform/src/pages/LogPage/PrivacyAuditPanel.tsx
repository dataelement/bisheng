import { Button, Input, Select } from "@bisheng/ui";
import { useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { locationContext } from "@/contexts/locationContext";
import { getPrivacyAudit, type AuditFilters, type PrivacyAudit, type PrivacyReport } from "@/controllers/API/privacyRedaction";
import { showApiError } from "@/controllers/request";
import { AuditActions, auditHits, auditTime, PrivacyAuditDetail } from "./PrivacyAuditDetail";

const pageSize = 50;
const scenes = ["workbench", "assistant", "workflow", "deep_research", "model"];
const metrics = [
  { key: "rewritten", label: "rewritten" },
  { key: "values", label: "values" },
  { key: "warn", label: "warnCount", color: "text-amber-600 dark:text-amber-400" },
  { key: "block", label: "blockCount", color: "text-destructive" },
] as const;
const shades = ["bg-blue-950", "bg-blue-800", "bg-blue-700", "bg-blue-600", "bg-blue-500", "bg-blue-400", "bg-blue-300", "bg-blue-200"];
const cell = "px-3 py-3 align-top";

export function PrivacyAuditPanel() {
  const { t, i18n } = useTranslation("model");
  const labels = useSelectLabels();
  const showTenant = !!useContext(locationContext).appConfig?.multiTenantEnabled;
  const [draft, setDraft] = useState<AuditFilters>({ days: 7 });
  const [query, setQuery] = useState({ filters: draft, offset: 0 });
  const [report, setReport] = useState<PrivacyReport>();
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [detail, setDetail] = useState<PrivacyAudit>();
  const [showDates, setShowDates] = useState(false);
  useEffect(() => {
    let current = true;
    setLoading(true);
    setFailed(false);
    setReport(undefined);
    getPrivacyAudit(query.filters, query.offset).then(result => {
      if (current) setReport(result);
    }).catch(error => {
      if (current) {
        setFailed(true);
        showApiError(error);
      }
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [query]);

  const earliest = new Date(Date.now() - (draft.days - 1) * 86400000).toISOString().slice(0, 10);
  const today = new Date().toISOString().slice(0, 10);
  const types = Object.entries(report?.types ?? {}).filter(([, count]) => count > 0).sort((a, b) => b[1] - a[1]);
  const total = types.reduce((sum, [, count]) => sum + count, 0);
  const number = new Intl.NumberFormat(i18n.language);

  return <section className="min-h-0 flex-1 space-y-4 overflow-auto px-4 pb-4 pt-4 text-sm">
    <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {metrics.map((metric) => <div className="rounded-xl border bg-background p-4" key={metric.key}>
        <dt className="text-xs font-medium text-muted-foreground">
          {metric.key === "rewritten" ? `${t("privacy.days", { count: query.filters.days })} · ` : ""}
          {t(`privacy.${metric.label}`)}
        </dt>
        <dd className={`mt-1 text-2xl font-semibold tabular-nums ${"color" in metric ? metric.color : ""}`}>
          {report ? number.format(report.counts[metric.key] ?? 0) : "—"}
        </dd>
      </div>)}
    </dl>
    <div className="space-y-2 rounded-xl border bg-background px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <h3 className="font-medium text-muted-foreground">{t("privacy.distribution")}</h3>
        <ul className="flex flex-wrap gap-x-3 gap-y-1">
          {types.map(([kind, count], index) => <li key={kind} className="flex items-center gap-1">
            <span aria-hidden="true" className={`size-2 rounded-sm ${shades[index % shades.length]}`} />
            {kind} {number.format(count)}
          </li>)}
        </ul>
      </div>
      <div className="flex h-2 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        {types.map(([kind, count], index) => <div key={kind} className={shades[index % shades.length]}
          style={{ width: `${100 * count / total}%` }} />)}
      </div>
    </div>
    <form className="flex flex-wrap items-center gap-2" onSubmit={event => {
      event.preventDefault();
      setQuery({ filters: draft, offset: 0 });
    }}>
      <Select {...labels} className="w-32 max-w-full" aria-label={t("privacy.auditTab")} value={String(draft.days)}
        options={[7, 30].map(count => ({ value: String(count), label: t("privacy.days", { count }) }))}
        onChange={value => setDraft({ ...draft, days: Number(value), start: undefined, end: undefined })} />
      {(["action", "scene"] as const).map(key => {
        const all = key === "scene" ? "scene" : "all";
        return <Select key={key} {...labels} className="w-36 max-w-full" aria-label={t(`privacy.${all}`)} value={draft[key] || all}
          options={[all, ...(key === "scene" ? scenes : ["mask", "warn", "block"])].map(value => ({ value, label: t(`privacy.${value}`) }))}
          onChange={value => setDraft({ ...draft, [key]: value === all ? undefined : String(value) })} />;
      })}
      <Input className="w-36 max-w-full" type="number" min={1} aria-label={t("privacy.user")} placeholder={t("privacy.user")}
        value={draft.user_id ?? ""} onChange={event => setDraft({ ...draft, user_id: event.target.value || undefined })} />
      <Button type="button" variant="outlined" color="default" aria-expanded={showDates} aria-controls="privacy-audit-dates"
        onClick={() => setShowDates(!showDates)}>
        {t("privacy.customDates")}{!showDates && (draft.start || draft.end) ? ` · ${draft.start ?? "—"} – ${draft.end ?? "—"}` : ""}
      </Button>
      <div id="privacy-audit-dates" className={showDates ? "flex max-w-full flex-wrap gap-2" : "hidden"}>
        {(["start", "end"] as const).map(key => <Input key={key} type="date" className="w-36 max-w-full"
          min={key === "end" ? draft.start || earliest : earliest} max={key === "start" ? draft.end || today : today}
          aria-label={t(`privacy.${key}`)} value={draft[key] ?? ""}
          onChange={event => setDraft({ ...draft, [key]: event.target.value || undefined })} />)}
      </div>
      <Button type="submit" disabled={loading}>{t("privacy.filter")}</Button>
    </form>
    <div className="overflow-x-auto">
      <table className="w-full min-w-[830px] text-sm">
        <thead className="border-b bg-muted/50 text-left text-xs font-medium text-muted-foreground">
          <tr>
            {["time", "user", ...(showTenant ? ["tenant"] : []), "sceneColumn", "application", "modelColumn", "hitColumn", "actionColumn"].map(key =>
              <th key={key} scope="col" className="px-3 py-2.5 font-medium">{t(`privacy.${key}`)}</th>)}
          </tr>
        </thead>
        <tbody className="divide-y">
          {report?.items.map(entry => <tr key={entry.request_id} className="cursor-pointer hover:bg-muted/40" onClick={() => setDetail(entry)}>
            <td className={`${cell} whitespace-nowrap tabular-nums`}>
              <button type="button" className="text-left text-foreground underline-offset-4 hover:text-primary hover:underline"
                aria-label={`${t("privacy.requestDetail")} · ${entry.request_id}`} onClick={event => {
                  event.stopPropagation();
                  setDetail(entry);
                }}>{auditTime(entry.create_time)}</button>
            </td>
            <td className={cell}>{entry.user_id ?? "—"}</td>
            {showTenant && <td className={cell}>{entry.tenant_id ?? "—"}</td>}
            <td className={`${cell} whitespace-nowrap`}>{t(`privacy.${entry.scene || "model"}`, { defaultValue: entry.scene || t("privacy.model") })}</td>
            <td className={`${cell} max-w-40 break-all`}>{entry.app_id || "—"}</td>
            <td className={cell}>{entry.model_id ?? "—"}</td>
            <td className={`${cell} max-w-80 break-words`}>{auditHits(entry)}</td>
            <td className={cell}><AuditActions entry={entry} /></td>
          </tr>)}
          {!report?.items.length && <tr>
            <td colSpan={showTenant ? 8 : 7} className="p-6 text-center text-muted-foreground">
              {t(loading ? "privacy.loading" : failed ? "privacy.auditLoadFailed" : "privacy.empty")}
            </td>
          </tr>}
        </tbody>
      </table>
    </div>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-xs text-muted-foreground">{t("privacy.retention")}</p>
      <div className="flex gap-2">
        <Button variant="outlined" color="default" size="small" disabled={loading || !query.offset}
          onClick={() => setQuery({ ...query, offset: query.offset - pageSize })}>{t("privacy.previous")}</Button>
        <Button variant="outlined" color="default" size="small" disabled={loading || query.offset + pageSize >= (report?.counts.total ?? 0)}
          onClick={() => setQuery({ ...query, offset: query.offset + pageSize })}>{t("privacy.next")}</Button>
      </div>
    </div>
    {detail && <PrivacyAuditDetail entry={detail} showTenant={showTenant} onClose={() => setDetail(undefined)} />}
  </section>;
}
