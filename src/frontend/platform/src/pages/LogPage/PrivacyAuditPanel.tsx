import { Button, Input, Select } from "@bisheng/ui";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { getPrivacyAudit, type AuditFilters, type PrivacyAudit, type PrivacyReport } from "@/controllers/API/privacyRedaction";
import { showApiError } from "@/controllers/request";

const pageSize = 50;
const scenes = ["workbench", "assistant", "workflow", "deep_research", "model"];
const metrics = ["rewritten", "values", "warn", "block"];

function affectedFields(hits: PrivacyAudit["hits"]) {
  const groups = new Map<number, PrivacyAudit["hits"]>();
  hits.forEach((hit, index) => {
    const field = hit.field ?? -(index + 1);
    if (!groups.has(field)) groups.set(field, []);
    groups.get(field)?.push(hit);
  });
  return Array.from(groups.values());
}

export function PrivacyAuditPanel() {
  const { t } = useTranslation("model");
  const labels = useSelectLabels();
  const [draft, setDraft] = useState<AuditFilters>({ days: 7 });
  const [query, setQuery] = useState({ filters: draft, offset: 0 });
  const [report, setReport] = useState<PrivacyReport>();
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let current = true;
    setLoading(true);
    setReport(undefined);
    getPrivacyAudit(query.filters, query.offset).then(result => {
      if (current) setReport(result);
    }).catch(error => { if (current) showApiError(error); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [query]);

  const earliest = new Date(Date.now() - (draft.days - 1) * 86400000).toISOString().slice(0, 10);
  const today = new Date().toISOString().slice(0, 10);
  return <section className="min-h-0 flex-1 space-y-4 overflow-auto p-3 text-sm">
    <form className="flex flex-wrap items-center gap-2" onSubmit={event => {
      event.preventDefault();
      setQuery({ filters: draft, offset: 0 });
    }}>
      <Select {...labels} aria-label={t("privacy.auditTab")} value={String(draft.days)}
        options={[7, 30].map(count => ({ value: String(count), label: t("privacy.days", { count }) }))}
        onChange={value => setDraft({ ...draft, days: Number(value), start: undefined, end: undefined })} />
      {(["start", "end"] as const).map(key => <Input key={key} type="date" className="w-40"
        min={key === "end" ? draft.start || earliest : earliest} max={key === "start" ? draft.end || today : today}
        aria-label={t(`privacy.${key}`)} value={draft[key] ?? ""}
        onChange={event => setDraft({ ...draft, [key]: event.target.value || undefined })} />)}
      {(["scene", "action"] as const).map(key => {
        const all = key === "scene" ? "scene" : "all";
        return <Select key={key} {...labels} aria-label={t(`privacy.${all}`)} value={draft[key] || all}
          options={[all, ...(key === "scene" ? scenes : ["mask", "warn", "block"])].map(value => ({ value, label: t(`privacy.${value}`) }))}
          onChange={value => setDraft({ ...draft, [key]: value === all ? undefined : String(value) })} />;
      })}
      <Input className="w-32" type="number" min={1} aria-label={t("privacy.user")} placeholder={t("privacy.user")}
        value={draft.user_id ?? ""} onChange={event => setDraft({ ...draft, user_id: event.target.value || undefined })} />
      <Button type="submit" disabled={loading}>{t("privacy.filter")}</Button>
    </form>
    {loading && <p>{t("privacy.loading")}</p>}
    {report && <>
      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        {metrics.map(metric => <div key={metric} className="rounded-lg border p-3">
          <dt>{t(`privacy.${["warn", "block"].includes(metric) ? metric + "Count" : metric}`)}</dt>
          <dd className="mt-1 text-xl font-semibold tabular-nums">{report.counts[metric] ?? 0}</dd>
        </div>)}
      </dl>
      <div className="flex flex-wrap gap-3">{t("privacy.distribution")}
        {Object.entries(report.types).map(([kind, count]) => <span key={kind}>{kind} · {count}</span>)}
      </div>
      {!report.items.length && <p>{t("privacy.empty")}</p>}
      {report.items.map(entry => <details key={entry.request_id} className="border-b pb-3">
        <summary className="cursor-pointer break-words">
          {entry.create_time} · {t(`privacy.${entry.scene || "model"}`)} · {t("privacy.user")} {entry.user_id ?? "—"} · {entry.request_id} · {t(entry.sent ? "privacy.sent" : "privacy.unsent")}
        </summary>
        <div className="mt-3 max-h-96 overflow-auto">
          <div className="sticky top-0 grid grid-cols-2 gap-3 bg-background py-2 font-medium">
            <span>{t("privacy.before")}</span><span>{t("privacy.after")}</span>
          </div>
          {affectedFields(entry.hits).map((hits, index) => <div key={index} className="grid grid-cols-2 gap-3 whitespace-pre-wrap break-all py-2 hover:bg-muted">
            <div>
              {hits.map((hit, n) => <div key={n}>
                {hit.role && t(`privacy.${hit.role}`, { defaultValue: hit.role })} · {hit.kind} · {t("privacy.hitLength", { count: hit.length })} · {t(`privacy.${hit.action}`)}
              </div>)}
              {hits.map((hit, n) => <span key={n}>{hit.before}<strong>{hit.preview}</strong>{hit.after}</span>)}
            </div>
            <div>{entry.sent ? <>
              {hits.map((hit, n) => <div key={n}>{hit.action === "warn" ? t("privacy.originalSent") : t("privacy.mask")}</div>)}
              {hits.map((hit, n) => <span key={n}>{hit.before}<mark>{hit.token || hit.preview}</mark>{hit.after}</span>)}
            </> : t("privacy.unsent")}</div>
          </div>)}
        </div>
      </details>)}
      <div className="flex gap-2">
        <Button variant="outline" disabled={!query.offset} onClick={() => setQuery({ ...query, offset: query.offset - pageSize })}>{t("privacy.previous")}</Button>
        <Button variant="outline" disabled={query.offset + pageSize >= (report.counts.total ?? 0)}
          onClick={() => setQuery({ ...query, offset: query.offset + pageSize })}>{t("privacy.next")}</Button>
      </div>
    </>}
  </section>;
}
