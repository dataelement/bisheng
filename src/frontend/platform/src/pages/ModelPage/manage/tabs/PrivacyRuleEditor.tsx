import { Button, Input, Segmented, Switch, Textarea } from "@bisheng/ui";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Sheet, SheetContent, SheetFooter, SheetTitle } from "@/components/bs-ui/sheet";
import type { PrivacyRule, PrivacySettings } from "@/controllers/API/privacyRedaction";
import { PrivacyActionPicker, PrivacyPreviewResult } from "./PrivacyRulePreview";

const NO_EXEMPTIONS: string[] = [];

export function PrivacyRuleEditor({ initial, usedKinds, editing, onClose, onSave }: {
  initial: PrivacyRule;
  usedKinds: string[];
  editing: boolean;
  onClose: () => void;
  onSave: (rule: PrivacyRule) => void;
}) {
  const { t } = useTranslation("model");
  const [rule, setRule] = useState(initial);
  const [source, setSource] = useState("");
  const valid = /^[A-Z0-9_]{1,27}$/.test(rule.kind) && !usedKinds.includes(rule.kind)
    && rule.expression.trim().length > 0 && rule.expression.length <= 1024;
  const previewRules = useMemo<PrivacySettings | null>(() => valid
    ? { enabled: true, builtin: {}, custom: [{ ...rule, enabled: true }] } : null, [rule, valid]);
  return (
    <Sheet open onOpenChange={(open) => { if (!open) onClose(); }}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 bg-background sm:max-w-[440px]"
        overlayClassName="bg-black/35" aria-describedby={undefined}>
        <header className="border-b px-5 pb-3 pt-5">
          <SheetTitle className="mb-0 text-base">{t(editing ? "privacy.editRule" : "privacy.add")}</SheetTitle>
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
          <div className="space-y-1.5">
            <label className="block text-sm font-medium" htmlFor="privacy-rule-kind">{t("privacy.kind")}</label>
            <Input id="privacy-rule-kind" value={rule.kind} placeholder="CONTRACT_NO" maxLength={27}
              onChange={(event) => setRule({ ...rule, kind: event.target.value.toUpperCase() })} />
            <p className="text-xs text-muted-foreground">{t("privacy.kindHint")}</p>
            {usedKinds.includes(rule.kind) && <p role="alert" className="text-xs text-destructive">{t("privacy.duplicateKind")}</p>}
          </div>
          <div className="space-y-1.5">
            <p className="text-sm font-medium">{t("privacy.mode")}</p>
            <Segmented size="small" aria-label={t("privacy.mode")} value={rule.mode}
              options={[{ value: "regex", label: t("privacy.regex") }, { value: "keyword", label: t("privacy.keyword") }]}
              onChange={(mode) => setRule({ ...rule, mode: mode as PrivacyRule["mode"] })} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="privacy-rule-expression" className="block text-sm font-medium">{t("privacy.expression")}</label>
            <Input id="privacy-rule-expression" value={rule.expression} maxLength={1024}
              placeholder={rule.mode === "regex" ? "HT-\\d{8}" : "CONTRACT"}
              onChange={(event) => setRule({ ...rule, expression: event.target.value })} />
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-3">
              <p className="text-sm font-medium">{t("privacy.onHit")}</p>
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <Switch size="small" checked={rule.enabled} onCheckedChange={(enabled) => setRule({ ...rule, enabled })} />
                {t("privacy.active")}
              </label>
            </div>
            <PrivacyActionPicker label={t("privacy.onHit")} value={rule.action} onChange={(action) => setRule({ ...rule, action })} />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="privacy-rule-test" className="block text-sm font-medium">{t("privacy.testText")}</label>
            <Textarea id="privacy-rule-test" value={source} placeholder={t("privacy.ruleSample")} maxLength={100000}
              onChange={(event) => setSource(event.target.value)} />
          </div>
          {valid && source && <PrivacyPreviewResult rules={previewRules} source={source}
            addExemptions={NO_EXEMPTIONS} removeExemptions={NO_EXEMPTIONS} />}
        </div>
        <SheetFooter className="flex flex-row justify-end gap-2 border-t p-4 sm:space-x-0">
          <Button variant="outlined" color="default" onClick={onClose}>{t("cancel", { ns: "bs" })}</Button>
          <Button disabled={!valid} onClick={() => onSave(rule)}>{t("privacy.save")}</Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}
