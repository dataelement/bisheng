import { Tag } from "@bisheng/ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/bs-ui/sheet";
import type { PrivacyAudit } from "@/controllers/API/privacyRedaction";

const ACTION_COLORS = { mask: "brand", warn: "warning", block: "danger" } as const;
const ACTIONS = ["block", "warn", "mask"] as const;

export function auditTime(value: string | undefined) {
  return value?.replace("T", " ").slice(0, 19) || "—";
}

export function auditHits(entry: PrivacyAudit) {
  const counts = new Map<string, number>();
  for (const hit of entry.hits) counts.set(hit.kind, (counts.get(hit.kind) ?? 0) + 1);
  return Array.from(counts, ([kind, count]) => `${kind} ×${count}`).join("、") || "—";
}

export function AuditActions({ entry }: { entry: PrivacyAudit }) {
  const { t } = useTranslation("model");
  return <div className="flex flex-wrap gap-1">
    {ACTIONS.filter((action) => entry.hits.some((hit) => hit.action === action)).map((action) =>
      <Tag size="small" color={ACTION_COLORS[action]} key={action}>{t(`privacy.${action}`)}</Tag>)}
  </div>;
}

function affectedFields(hits: PrivacyAudit["hits"]) {
  const byField = new Map<number, PrivacyAudit["hits"]>();
  hits.forEach((hit, index) => {
    const field = hit.field ?? -(index + 1);
    const items = byField.get(field);
    if (items) items.push(hit);
    else byField.set(field, [hit]);
  });
  return [...byField.values()];
}

export function PrivacyAuditDetail({ entry, showTenant, onClose }: {
  entry: PrivacyAudit;
  showTenant: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation("model");
  const [highlight, setHighlight] = useState("");
  const scene = t(`privacy.${entry.scene || "model"}`, { defaultValue: entry.scene || t("privacy.model") });
  const sceneAndUser = [auditTime(entry.create_time), `${t("privacy.user")} ${entry.user_name || "—"}`, scene];
  return <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
    <SheetContent side="right" className="flex w-full flex-col gap-0 bg-background sm:max-w-[min(90vw,1100px)]" overlayClassName="bg-black/35">
      <header className="border-b px-5 py-4">
        <SheetTitle className="mb-1 text-base">{t("privacy.requestDetail")}</SheetTitle>
        <SheetDescription className="text-xs">{sceneAndUser.join(" · ")}</SheetDescription>
      </header>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
          {showTenant && <span>{t("privacy.tenant")} <strong>{entry.tenant_name || "—"}</strong></span>}
          <span>{t("privacy.application")} <strong>{entry.app_name || "—"}</strong></span>
          <span>{t("privacy.modelColumn")} <strong>{entry.model_name || "—"}</strong></span>
          <AuditActions entry={entry} />
          <span>{t("privacy.hitColumn")} <strong>{auditHits(entry)}</strong></span>
          <span>{t(entry.sent ? "privacy.sent" : "privacy.unsent")}</span>
          <span className="break-all text-muted-foreground">{t("privacy.requestId")} {entry.request_id}</span>
        </div>
        <div className="overflow-auto rounded-lg border">
          <div className="min-w-[400px]">
            <div className="grid grid-cols-2 divide-x border-b bg-muted/50 text-xs font-medium text-muted-foreground">
              <div className="p-3">{t("privacy.before")}</div>
              <div className="p-3">{t("privacy.after")}</div>
            </div>
            {affectedFields(entry.hits).map((hits, field) => <div key={field} className="grid grid-cols-2 divide-x border-b border-dashed last:border-b-0">
              {(["before", "after"] as const).map((side) => <div key={side} className="min-w-0 whitespace-pre-wrap break-words p-3 text-sm leading-relaxed">
                {hits[0]?.role && <p className="mb-1 text-xs text-muted-foreground">{t(`privacy.${hits[0].role}`, { defaultValue: hits[0].role })}</p>}
                {side === "after" && !entry.sent ? <span className="text-muted-foreground">{t("privacy.unsent")}</span>
                  : hits.map((hit, index) => {
                    const key = `${field}:${index}`;
                    const display = side === "before" ? [hit.kind, hit.preview, t("privacy.hitLength", { count: hit.length })].join(" · ")
                      : hit.action === "warn" ? `${hit.preview} · ${t("privacy.originalSent")}` : hit.token || hit.preview;
                    return <span key={key}>{hit.before}<mark tabIndex={0}
                      onMouseEnter={() => setHighlight(key)} onMouseLeave={() => setHighlight("")}
                      onFocus={() => setHighlight(key)} onBlur={() => setHighlight("")}
                      className={`box-decoration-clone rounded px-1 ${highlight === key ? "bg-primary/25 text-primary" : side === "after" ? "bg-primary/10 text-primary" : "bg-muted text-foreground"}`}>
                      {display}
                    </mark>{hit.after}</span>;
                  })}
              </div>)}
            </div>)}
          </div>
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">{t("privacy.detailNote")}</p>
      </div>
    </SheetContent>
  </Sheet>;
}
