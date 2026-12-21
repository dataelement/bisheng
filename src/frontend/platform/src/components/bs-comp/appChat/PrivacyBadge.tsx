import { ShieldCheck } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { PrivacyAudit } from "@/controllers/API/privacyRedaction";

interface PrivacyBadgeProps { entries: PrivacyAudit[] }

export function PrivacyBadge({ entries }: PrivacyBadgeProps) {
  const { t } = useTranslation("model");
  if (!entries.length) return null;
  return <details className="mb-2 text-sm">
    <summary className="cursor-pointer">
      <ShieldCheck className="mr-1 inline size-4" aria-hidden />
      {t("privacy.messageHits", { count: Math.max(...entries.map(entry => entry.question_hits ?? 0)) })}
    </summary>
    {entries.map(entry => <div key={entry.request_id} className="pl-5">
      <div>{entry.request_id} · {t(entry.sent ? "privacy.sent" : "privacy.unsent")}</div>
      {entry.hits.map((hit, index) => <div key={index}>
        {hit.kind} · {hit.preview} · {t(`privacy.${hit.action}`)}
        {entry.sent && hit.action === "warn" && <> · {t("privacy.originalSent")}</>}
      </div>)}
    </div>)}
  </details>;
}
