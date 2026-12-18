import { Button, Input, Switch, Tag, toast } from "@bisheng/ui";
import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  getPrivacySettings,
  savePrivacySettings,
  type PrivacyProfile,
  type PrivacyRule,
  type PrivacySettings,
} from "@/controllers/API/privacyRedaction";
import { PrivacyAuditPanel } from "@/pages/LogPage/PrivacyAuditPanel";
import { showApiError } from "@/controllers/request";
import { PrivacyActionPicker, PrivacyRulePreview } from "./PrivacyRulePreview";
import { PrivacyRuleEditor } from "./PrivacyRuleEditor";

const BUILTIN_EXAMPLES: Record<string, string> = {
  PRIVATE_KEY: "-----BEGIN RSA PRIVATE KEY-----",
  API_KEY: "sk-proj-Ab3x…",
  TOKEN: "eyJhbGciOi…",
  PASSWORD: "mysql://app:Pa55…@db",
  EMAIL: "wei@example.com",
  ID_CARD: "1101 0519 4912 3100 2X",
  BANK_CARD: "6222 0212 3456 7890 128",
  PHONE: "138 0013 8000",
};
const EMPTY_RULE: PrivacyRule = { kind: "", expression: "", mode: "regex", action: "mask", enabled: true };
const CARD = "min-w-0 rounded-xl border bg-background p-4";
const HEADER_CELL = "bg-muted/70 px-2 py-2 text-left text-xs font-medium text-muted-foreground";
const CELL = "px-2 py-2 align-middle";

export function PrivacyRedaction() {
  const { t } = useTranslation("model");
  const [saved, setSaved] = useState<PrivacyProfile | null>(null);
  const [rules, setRules] = useState<PrivacySettings | null>(null);
  const [addedExemptions, setAddedExemptions] = useState<string[]>([]);
  const [removeExemptions, setRemoveExemptions] = useState<string[]>([]);
  const [exemption, setExemption] = useState("");
  const [editor, setEditor] = useState<number | null>(null);
  const [audit, setAudit] = useState(false);
  const [pending, setPending] = useState(false);
  const [loadError, setLoadError] = useState(false);

  const additions = useMemo(() => exemption && !addedExemptions.includes(exemption) && addedExemptions.length < 100
    ? [...addedExemptions, exemption] : addedExemptions, [addedExemptions, exemption]);

  useEffect(() => {
    let active = true;
    getPrivacySettings().then((value) => {
      if (active) {
        setSaved(value);
        setRules(value.rules);
      }
    }).catch((error) => {
      if (active) {
        setLoadError(true);
        showApiError(error);
      }
    });
    return () => { active = false; };
  }, []);

  if (!rules || !saved) return <p className="p-4">{t(loadError ? "privacy.loadFailed" : "privacy.loading")}</p>;

  const reset = () => {
    setRules(saved.rules);
    setAddedExemptions([]);
    setRemoveExemptions([]);
    setExemption("");
  };
  const save = async () => {
    setPending(true);
    try {
      const next = await savePrivacySettings(rules, additions, removeExemptions);
      setSaved(next);
      setRules(next.rules);
      setAddedExemptions([]);
      setRemoveExemptions([]);
      setExemption("");
      toast.show({ type: "success", message: t("model.saveSuccess") });
    } catch (error) {
      showApiError(error);
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="space-y-5 px-1 py-4 sm:px-4">
      <div className="grid gap-4 xl:grid-cols-[minmax(0,7fr)_minmax(290px,3fr)] xl:items-start">
        <div className="min-w-0 space-y-3">
          <div className="flex items-center gap-3 rounded-xl bg-primary/10 p-4">
            <Switch size="small" id="privacy-enabled" checked={rules.enabled} disabled={pending}
              aria-describedby="privacy-enabled-description" onCheckedChange={(enabled) => setRules({ ...rules, enabled })} />
            <div className="min-w-0">
              <label htmlFor="privacy-enabled" className="text-sm font-semibold">{t("privacy.enable")}</label>
              <p id="privacy-enabled-description" className="mt-1 text-xs leading-relaxed text-muted-foreground">
                {t(rules.enabled ? "privacy.enabledHint" : "privacy.disabledHint")}
              </p>
            </div>
          </div>

          <section className={CARD} aria-labelledby="privacy-builtin-heading">
            <h3 id="privacy-builtin-heading" className="text-sm font-semibold">{t("privacy.builtin")}</h3>
            <p className="mb-3 mt-1 text-xs text-muted-foreground">{t("privacy.builtinHint")}</p>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[560px] text-sm">
                <thead><tr>
                  {["kind", "recognition", "example", "active", "onHit"].map((key) => (
                    <th key={key} scope="col" className={HEADER_CELL}>{t(`privacy.${key}`)}</th>
                  ))}
                </tr></thead>
                <tbody className="divide-y">
                  {Object.keys(BUILTIN_EXAMPLES).filter((kind) => kind in rules.builtin).map((kind) => {
                    const rule = rules.builtin[kind];
                    return (
                      <tr key={kind} className={rule.enabled ? undefined : "text-muted-foreground"}>
                        <th scope="row" className={`${CELL} text-left text-xs font-semibold`}>{kind}</th>
                        <td className={`${CELL} text-xs leading-relaxed text-muted-foreground`}>{t(`privacy.recognizers.${kind}`)}</td>
                        <td className={`${CELL} max-w-36 break-all font-mono text-xs`}>{BUILTIN_EXAMPLES[kind]}</td>
                        <td className={CELL}>
                          <Switch size="small" checked={rule.enabled} disabled={pending} aria-label={`${kind} · ${t("privacy.active")}`}
                            onCheckedChange={(enabled) => setRules({ ...rules, builtin: { ...rules.builtin, [kind]: { ...rule, enabled } } })} />
                        </td>
                        <td className={`${CELL} whitespace-nowrap`}>
                          <PrivacyActionPicker label={`${kind} · ${t("privacy.onHit")}`} value={rule.action} disabled={pending || !rule.enabled}
                            onChange={(action) => setRules({ ...rules, builtin: { ...rules.builtin, [kind]: { ...rule, action } } })} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <section className={CARD} aria-labelledby="privacy-custom-heading">
            <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
              <div>
                <h3 id="privacy-custom-heading" className="text-sm font-semibold">{t("privacy.custom")}</h3>
                <p className="mt-1 text-xs text-muted-foreground">{t("privacy.customHint")}</p>
              </div>
              <Button variant="outlined" color="default" size="small" disabled={pending || rules.custom.length >= 100}
                onClick={() => setEditor(-1)}>{t("privacy.add")}</Button>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[500px] text-sm">
                <thead><tr>
                  {["kind", "mode", "onHit"].map((key) => <th key={key} scope="col" className={HEADER_CELL}>{t(`privacy.${key}`)}</th>)}
                  <th scope="col" className={HEADER_CELL}><span className="sr-only">{t("privacy.editRule")}</span></th>
                </tr></thead>
                <tbody className="divide-y">
                  {rules.custom.map((rule, index) => (
                    <tr key={rule.kind}>
                      <th scope="row" className={`${CELL} text-left text-xs font-semibold`}>{rule.kind}</th>
                      <td className={`${CELL} text-xs`}>
                        <span className="mr-2 text-muted-foreground">{t(`privacy.${rule.mode}`)}</span><code className="break-all">{rule.expression}</code>
                      </td>
                      <td className={`${CELL} whitespace-nowrap`}>
                        <PrivacyActionPicker label={`${rule.kind} · ${t("privacy.onHit")}`} value={rule.action} disabled={pending || !rule.enabled}
                          onChange={(action) => setRules({ ...rules, custom: rules.custom.map((item, i) => i === index ? { ...item, action } : item) })} />
                      </td>
                      <td className={`${CELL} text-right`}>
                        <div className="flex justify-end gap-1">
                          <Button variant="link" size="small" disabled={pending} onClick={() => setEditor(index)}>{t("privacy.edit")}</Button>
                          <Button variant="link" size="small" className="text-destructive" disabled={pending}
                            onClick={() => setRules({ ...rules, custom: rules.custom.filter((_, i) => i !== index) })}>{t("privacy.remove")}</Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {rules.custom.length === 0 && <tr><td colSpan={4} className="py-4 text-center text-xs text-muted-foreground">{t("privacy.noCustom")}</td></tr>}
                </tbody>
              </table>
            </div>
          </section>

          <section className={CARD} aria-labelledby="privacy-exemptions-heading">
            <h3 id="privacy-exemptions-heading" className="text-sm font-semibold">{t("privacy.exemptions")}</h3>
            <p className="my-2 text-xs leading-relaxed text-muted-foreground">{t("privacy.exemptionsHint")}</p>
            <div className="flex flex-wrap items-center gap-2 rounded-md border p-1.5">
              {Object.entries(saved.exemptions).filter(([key]) => !removeExemptions.includes(key)).map(([key, value]) => (
                <Tag key={key} closable closeLabel={t("privacy.remove")} disabled={pending}
                  onClose={() => setRemoveExemptions((items) => [...items, key])} maxWidth={240}>{value}</Tag>
              ))}
              {addedExemptions.map((value) => (
                <Tag key={value} closable closeLabel={t("privacy.remove")} disabled={pending}
                  onClose={() => setAddedExemptions((items) => items.filter((item) => item !== value))} maxWidth={240}>{value}</Tag>
              ))}
              <Input borderless className="min-w-48 flex-1" type="text" autoComplete="off" value={exemption} maxLength={1024}
                aria-label={t("privacy.newExemption")} placeholder={t("privacy.newExemption")}
                disabled={pending || addedExemptions.length >= 100} onChange={(event) => setExemption(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key !== "Enter" || event.nativeEvent.isComposing || !exemption) return;
                  event.preventDefault();
                  setAddedExemptions(additions);
                  setExemption("");
                }} />
            </div>
          </section>
        </div>
        <PrivacyRulePreview rules={rules} addExemptions={additions} removeExemptions={removeExemptions} />
      </div>

      <div className="flex flex-wrap items-center justify-center gap-2 border-t pt-4">
        <Button variant="outlined" color="default" disabled={pending} onClick={reset}>{t("cancel", { ns: "bs" })}</Button>
        <Button disabled={pending} onClick={() => void save()}>{t("privacy.save")}</Button>
      </div>
      <Button variant="link" aria-expanded={audit} onClick={() => setAudit(!audit)}>{t("privacy.audit")}</Button>
      {audit && <PrivacyAuditPanel />}
      {editor !== null && <PrivacyRuleEditor initial={rules.custom[editor] ?? EMPTY_RULE} editing={editor >= 0}
        usedKinds={[...Object.keys(BUILTIN_EXAMPLES), ...rules.custom.flatMap((item, i) => i === editor ? [] : [item.kind])]}
        onClose={() => setEditor(null)} onSave={(rule) => {
          setRules({ ...rules, custom: editor < 0 ? [...rules.custom, rule] : rules.custom.map((item, i) => i === editor ? rule : item) });
          setEditor(null);
        }} />}
    </div>
  );
}
