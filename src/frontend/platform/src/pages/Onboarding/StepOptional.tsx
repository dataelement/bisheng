import { Button, Input, PasswordInput } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useContext, useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { locationContext } from "@/contexts/locationContext";
import { handleUiRequest } from "@/controllers/request";
import { getWorkstationConfigApi } from "@/controllers/API";
import { runCapabilityCheck, type InlineCheckResult, type OnboardingSettings } from "@/controllers/API/onboarding";
import { CheckRows } from "./CheckRows";
import { ToolConfigButton } from "./ToolConfigButton";
import { useGuideSettings } from "./useGuideSettings";

interface ItemProps {
    id: string;
    open: boolean;
    onToggle: () => void;
    children: ReactNode;
}

function Item({ id, open, onToggle, children }: ItemProps) {
    const { t } = useTranslation("onboarding");
    return (
        <div className="border-b border-fill-2 last:border-b-0" data-testid={`onboarding-optional-${id}`}>
            <button type="button" className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-fill-1" aria-expanded={open} onClick={onToggle}>
                <span className="min-w-0 flex-1">
                    <span className="block">{t(`optional.items.${id}.title`)}</span>
                    <span className="block text-sm text-text-3">{t(`optional.items.${id}.desc`)}</span>
                </span>
                <Outlined.Right className={`size-4 text-text-3 transition-transform ${open ? "rotate-90" : ""}`} />
            </button>
            {open && (
                <div className="flex flex-col gap-3 px-4 pb-4">
                    <p className="text-sm text-text-2">{t(`optional.items.${id}.how`)}</p>
                    {children}
                </div>
            )}
        </div>
    );
}

/** Config fields written through PATCH /onboarding/settings; secrets are write-only. */
function SettingsFields({ fields, secrets, testId, check }: { fields: string[]; secrets: string[]; testId: string; check: "office" | "information" }) {
    const { t } = useTranslation("onboarding");
    const { settings, saving, save } = useGuideSettings();
    const [draft, setDraft] = useState<OnboardingSettings>({});
    const [result, setResult] = useState<InlineCheckResult[] | "running" | null>(null);
    const handleSave = handleUiRequest(async () => {
        await save(draft, secrets);
        // AC-14: check the service right after saving it.
        setResult("running");
        try {
            setResult(await runCapabilityCheck(check));
        } catch (error) {
            setResult(null);
            throw error;
        }
    });
    useEffect(() => {
        if (settings) setDraft(Object.fromEntries(fields.map((key) => [key, settings[key] ?? ""])));
    }, [settings, fields]);
    return (
        <>
            {[...fields, ...secrets].map((key) => {
                const Field = secrets.includes(key) ? PasswordInput : Input;
                return (
                    <label key={key} className="flex flex-col gap-1.5">
                        <span className="text-sm text-text-2">{t(`optional.fields.${key.replace(/\./g, "_")}`)}</span>
                        <Field
                            placeholder={secrets.includes(key) ? t("settings.secretPlaceholder") : undefined}
                            value={String(draft[key] ?? "")}
                            onChange={(event) => setDraft((previous) => ({ ...previous, [key]: event.target.value }))}
                        />
                    </label>
                );
            })}
            <div>
                <Button loading={saving || result === "running"} disabled={!settings} onClick={handleSave} data-testid={testId}>
                    {t("save")}
                </Button>
            </div>
            {result === "running" && <p className="text-sm text-text-3">{t("check.running")}</p>}
            {Array.isArray(result) && <CheckRows rows={result} />}
        </>
    );
}

// The two fixed fields lists keep a stable identity for the effect above.
const OFFICE_FIELDS = ["env.office_url"];
const OFFICE_SECRETS = ["office_jwt_secret"];
const INFO_FIELDS = ["information_conf.base_url"];
const INFO_SECRETS = ["information_conf.api_key"];

interface StepOptionalProps {
    onGoTo: (step: "models" | "default_models") => void;
}

/** Step 7 (AC-14): optional capabilities in three groups, each with the platform's own configuration. */
export function StepOptional({ onGoTo }: StepOptionalProps) {
    const { t } = useTranslation("onboarding");
    const { appConfig } = useContext(locationContext);
    const [open, setOpen] = useState<string | null>(null);
    // Empty once the subscription service is configured, or when the admin cleared the guide address.
    const { data: workstation } = useQuery({ queryKey: ["onboarding", "workstation-config"], queryFn: () => getWorkstationConfigApi() });
    const guideUrl: string = workstation?.subscription?.setup_guide_url || "";
    const item = (id: string, children: ReactNode) => (
        <Item key={id} id={id} open={open === id} onToggle={() => setOpen(open === id ? null : id)}>
            {children}
        </Item>
    );
    const modelLinks = (
        <div className="flex flex-wrap gap-3">
            <Button variant="outlined" color="default" onClick={() => onGoTo("default_models")}>{t("optional.toDefaultModels")}</Button>
            <Button variant="text" onClick={() => onGoTo("models")}>{t("optional.toModels")}</Button>
        </div>
    );
    const groups: { id: string; items: ReactNode[] }[] = [
        { id: "models", items: ["vision", "speech", "rerank"].map((id) => item(id, modelLinks)) },
        {
            id: "services",
            items: [
                item("webSearch", <div className="flex items-center gap-3"><ToolConfigButton toolKeys={["web_search"]} testId="onboarding-web-search-configure" /></div>),
                item("imageGen", <div className="flex items-center gap-3"><ToolConfigButton toolKeys={["dalle_image_generator", "image_generation"]} testId="onboarding-image-gen-configure" /></div>),
                item("office", <SettingsFields fields={OFFICE_FIELDS} secrets={OFFICE_SECRETS} testId="onboarding-office-save" check="office" />),
                item("info", (
                    <>
                        {guideUrl && (
                            <a className="text-sm text-blue-main" href={guideUrl} target="_blank" rel="noreferrer" data-testid="onboarding-info-guide">
                                {t("optional.infoGuide")}
                            </a>
                        )}
                        <SettingsFields fields={INFO_FIELDS} secrets={INFO_SECRETS} testId="onboarding-info-save" check="information" />
                    </>
                )),
            ],
        },
    ];
    // Sensitive-word review exists only in the commercial edition (design decision 8: link, not embedded).
    if (appConfig.isPro)
        groups.push({ id: "safety", items: [item("sensitive", <Link className="text-sm text-blue-main" to="/build/client">{t("optional.toWorkbench")}</Link>)] });

    return (
        <div className="flex flex-col gap-5" data-testid="onboarding-optional">
            {groups.map((group) => (
                <section key={group.id}>
                    <h3 className="mb-2 font-medium">{t(`optional.groups.${group.id}`)}</h3>
                    <div className="rounded-xl border border-border-base bg-bg-page">{group.items}</div>
                </section>
            ))}
        </div>
    );
}
