import { Button, Segmented, Tag, Textarea } from "@bisheng/ui";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { previewPrivacy, type PrivacyAction, type PrivacyPreview, type PrivacySettings } from "@/controllers/API/privacyRedaction";

const ACTIONS = ["mask", "warn", "block"] as const;
const TOKEN = /(\{\{[A-Z0-9_]{1,27}_[a-z0-9]{8}\}\})/gi;

export function PrivacyActionPicker({ label, value, disabled, onChange }: {
  label: string;
  value: PrivacyAction;
  disabled?: boolean;
  onChange: (value: PrivacyAction) => void;
}) {
  const { t } = useTranslation("model");
  return <Segmented size="small" aria-label={label} value={value} disabled={disabled}
    options={ACTIONS.map((action) => ({ value: action, label: t(`privacy.${action}`) }))}
    onChange={(action) => onChange(action as PrivacyAction)} />;
}

interface PreviewProps {
  rules: PrivacySettings | null;
  source: string;
  addExemptions: string[];
  removeExemptions: string[];
}

export function PrivacyPreviewResult({ rules, source, addExemptions, removeExemptions }: PreviewProps) {
  const { t } = useTranslation("model");
  const [result, setResult] = useState<PrivacyPreview | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setResult(null);
    setFailed(false);
    if (!rules || !source) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const value = await previewPrivacy(rules, source, addExemptions, removeExemptions, controller.signal);
        if (!controller.signal.aborted) setResult(value);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }, 400);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [rules, source, addExemptions, removeExemptions]);

  const counts = Object.entries(result?.counts ?? {});
  const count = counts.reduce((sum, [, hits]) => sum + hits, 0);
  return (
    <div className="space-y-2" aria-live="polite">
      <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-muted-foreground">
        <span>{t("privacy.previewOutput")}</span>
        {result?.counts && <span>{t("privacy.messageHits", { count })}</span>}
      </div>
      <div className="min-h-16 whitespace-pre-wrap break-all rounded-md bg-muted/60 p-3 text-sm">
        {failed ? <span className="text-destructive">{t("privacy.previewFailed")}</span>
          : result?.blocked ? <span className="text-destructive">{[t("privacy.blocked"), ...result.kinds].join(" · ")}</span>
          : result ? result.text.split(TOKEN).map((part, i) => i % 2
            ? <mark className="rounded bg-primary/10 px-0.5 font-mono text-primary" key={i}>{part}</mark> : part)
          : <span className="text-muted-foreground">{t(rules && source ? "privacy.loading" : "privacy.previewEmpty")}</span>}
      </div>
      {counts.length > 0 && <div className="flex flex-wrap gap-1.5">
        {counts.map(([kind, hits]) => <Tag key={kind} color="brand" size="small">{kind} ×{hits}</Tag>)}
      </div>}
    </div>
  );
}

export function PrivacyRulePreview({ rules, addExemptions, removeExemptions }: Omit<PreviewProps, "source">) {
  const { t } = useTranslation("model");
  const [source, setSource] = useState(() => t("privacy.sample"));
  return (
    <aside className="min-w-0 space-y-4 rounded-xl border bg-background p-4">
      <div>
        <h3 className="text-sm font-semibold">{t("privacy.preview")}</h3>
        <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{t("privacy.previewHint")}</p>
      </div>
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <label htmlFor="privacy-preview-source" className="text-xs text-muted-foreground">{t("privacy.previewInput")}</label>
          <Button variant="link" size="small" onClick={() => setSource(t("privacy.sample"))}>{t("privacy.resetSample")}</Button>
        </div>
        <Textarea id="privacy-preview-source" rows={8} value={source} maxLength={100000}
          onChange={(event) => setSource(event.target.value)} />
      </div>
      <PrivacyPreviewResult rules={rules} source={source} addExemptions={addExemptions} removeExemptions={removeExemptions} />
    </aside>
  );
}
