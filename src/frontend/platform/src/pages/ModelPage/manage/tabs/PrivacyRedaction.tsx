import { Button, Input, Select, Switch, Textarea, toast } from "@bisheng/ui";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import {
  getPrivacySettings,
  previewPrivacy,
  savePrivacySettings,
  type PrivacyAction,
  type PrivacyRule,
  type PrivacySettings,
} from "@/controllers/API/privacyRedaction";
import { PrivacyAuditPanel } from "@/pages/LogPage/PrivacyAuditPanel";
import { showApiError } from "@/controllers/request";

type AvailableRule = Pick<PrivacyRule, "enabled" | "action">;

export function PrivacyRedaction() {
  const { t } = useTranslation("model");
  const selectLabels = useSelectLabels();
  const [rules, setRules] = useState<PrivacySettings | null>(null);
  const [exemptions, setExemptions] = useState<Record<string, string>>({});
  const [removeExemptions, setRemoveExemptions] = useState<string[]>([]);
  const [exemption, setExemption] = useState("");
  const [source, setSource] = useState("");
  const [preview, setPreview] = useState<{ text: string; blocked: boolean; kinds: string[] } | null>(null);
  const [audit, setAudit] = useState(false);
  const [pending, setPending] = useState(false);
  const [loadError, setLoadError] = useState(false);

  useEffect(() => { setPreview(null); }, [rules, exemption, removeExemptions, source]);

  useEffect(() => {
    let active = true;
    getPrivacySettings().then((value) => {
      if (active) {
        setRules(value.rules);
        setExemptions(value.exemptions);
      }
    }).catch((error) => {
      if (active) {
        setLoadError(true);
        showApiError(error);
      }
    });
    return () => { active = false; };
  }, []);

  if (!rules) return <p>{t(loadError ? "privacy.loadFailed" : "privacy.loading")}</p>;

  const actions = (["mask", "warn", "block"] as const).map((value) => ({
    value,
    label: t(`privacy.${value}`),
  }));
  const run = async (operation: () => Promise<void>) => {
    setPending(true);
    try { await operation(); } catch (error) { showApiError(error); }
    finally { setPending(false); }
  };
  const controls = (label: string, rule: AvailableRule, update: (next: AvailableRule) => void) => (
    <div className="flex items-center gap-3">
      <Switch aria-label={label} checked={rule.enabled} onCheckedChange={(enabled) => update({ ...rule, enabled })} />
      <Select {...selectLabels} aria-label={label} value={rule.action} options={actions}
        onChange={(action) => update({ ...rule, action: action as PrivacyAction })} />
    </div>
  );
  const updateCustom = (index: number, next: PrivacyRule) =>
    setRules({ ...rules, custom: rules.custom.map((item, i) => i === index ? next : item) });

  return (
    <div className="space-y-4 p-4">
      <label className="flex items-center gap-2">
        <Switch checked={rules.enabled} onCheckedChange={(enabled) => setRules({ ...rules, enabled })} />
        {t("privacy.enable")}
      </label>
      {Object.entries(rules.builtin).map(([kind, rule]) => (
        <div className="flex items-center justify-between gap-3" key={kind}>
          <span>{kind}</span>
          {controls(kind, rule, (next) => setRules({ ...rules, builtin: { ...rules.builtin, [kind]: next } }))}
        </div>
      ))}
      <h3>{t("privacy.custom")}</h3>
      {rules.custom.map((rule, index) => (
        <div className="flex flex-wrap items-center gap-2" key={index}>
          <Input aria-label={t("privacy.kind")} value={rule.kind} placeholder={t("privacy.kind")}
            onChange={(event) => updateCustom(index, { ...rule, kind: event.target.value })} />
          <Select {...selectLabels} aria-label={t("privacy.mode")} value={rule.mode}
            options={[{ value: "regex", label: t("privacy.regex") }, { value: "keyword", label: t("privacy.keyword") }]}
            onChange={(mode) => updateCustom(index, { ...rule, mode: mode as PrivacyRule["mode"] })} />
          <Input aria-label={t("privacy.expression")} value={rule.expression} placeholder={t("privacy.expression")}
            onChange={(event) => updateCustom(index, { ...rule, expression: event.target.value })} />
          {controls(rule.kind || t("privacy.custom"), rule, (next) => updateCustom(index, { ...rule, ...next }))}
          <Button variant="outline" onClick={() => setRules({ ...rules, custom: rules.custom.filter((_, i) => i !== index) })}>
            {t("privacy.remove")}
          </Button>
        </div>
      ))}
      <h3>{t("privacy.exemptions")}</h3>
      {Object.entries(exemptions).filter(([key]) => !removeExemptions.includes(key)).map(([key, value]) => (
        <div className="flex items-center gap-2" key={key}>
          {value}
          <Button variant="outline" onClick={() => setRemoveExemptions((items) => [...items, key])}>
            {t("privacy.remove")}
          </Button>
        </div>
      ))}
      <Input aria-label={t("privacy.exemptions")} placeholder={t("privacy.newExemption")} type="password"
        value={exemption} onChange={(event) => setExemption(event.target.value)} />
      <div className="flex gap-2">
        <Button variant="outline" disabled={pending || rules.custom.length >= 100} onClick={() =>
          setRules({ ...rules, custom: [...rules.custom, { kind: "", expression: "", mode: "regex", action: "mask", enabled: true }] })
        }>{t("privacy.add")}</Button>
        <Button disabled={pending} onClick={() => void run(async () => {
          const profile = await savePrivacySettings(rules, exemption ? [exemption] : [], removeExemptions);
          setRules(profile.rules);
          setExemptions(profile.exemptions);
          setRemoveExemptions([]);
          setExemption("");
          toast.show({ type: "success", message: t("model.saveSuccess") });
        })}>{t("privacy.save")}</Button>
      </div>
      <Textarea aria-label={t("privacy.preview")} value={source} onChange={(event) => setSource(event.target.value)} />
      <Button variant="outline" disabled={pending || !source} onClick={() => void run(async () => {
        setPreview(await previewPrivacy(rules, source, exemption ? [exemption] : [], removeExemptions));
      })}>{t("privacy.preview")}</Button>
      {preview && <pre className="whitespace-pre-wrap">{preview.blocked ? [t("privacy.blocked"), ...preview.kinds].join(" · ") : preview.text}</pre>}
      <div><Button variant="outline" onClick={() => setAudit(!audit)}>{t("privacy.audit")}</Button></div>
      {audit && <PrivacyAuditPanel />}
    </div>
  );
}
