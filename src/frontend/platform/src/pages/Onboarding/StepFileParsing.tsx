import { Button, Input, PasswordInput, Segmented, Select } from "@bisheng/ui";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { handleUiRequest } from "@/controllers/request";
import { runParseTest, type OnboardingSettings, type ParseTestResult } from "@/controllers/API/onboarding";
import { useGuideSettings } from "./useGuideSettings";

const PROVIDER_KEY = "knowledges.loader_provider";
// "local" makes every provider fall back to the built-in parser (ParseType.LOCAL).
const LOCAL = "local";

// Fields per external parsing service; keys are the whitelisted config keys (settings_merge.ALLOWED_KEYS).
const PROVIDER_FIELDS: Record<string, { key: string; secret?: boolean }[]> = {
    etl4lm: [{ key: "knowledges.etl4lm.url" }, { key: "knowledges.etl4lm.ocr_sdk_url" }],
    mineru: [{ key: "knowledges.mineru.url" }],
    mineru_v4: [{ key: "knowledges.mineru_v4.api_url" }],
    paddle_ocr: [{ key: "knowledges.paddle_ocr.url" }, { key: "knowledges.paddle_ocr.auth_token", secret: true }],
    minicpm_ocr: [
        { key: "knowledges.minicpm_ocr.base_url" },
        { key: "knowledges.minicpm_ocr.model" },
        { key: "knowledges.minicpm_ocr.api_key", secret: true },
    ],
};
const PROVIDER_LABELS: Record<string, string> = {
    etl4lm: "ETL4LM",
    mineru: "MinerU",
    mineru_v4: "MinerU V4",
    paddle_ocr: "PaddleOCR",
    minicpm_ocr: "MiniCPM-OCR",
};

/** Step 4 (AC-11): built-in parsing or one external service, written key by key. */
export function StepFileParsing() {
    const { t } = useTranslation("onboarding");
    const selectLabels = useSelectLabels();
    const { settings, saving, save } = useGuideSettings();
    const [draft, setDraft] = useState<OnboardingSettings>({});
    const [test, setTest] = useState<ParseTestResult | "running" | null>(null);

    useEffect(() => {
        if (!settings) return;
        const keys = Object.values(PROVIDER_FIELDS).flat().filter((field) => !field.secret).map((field) => field.key);
        setDraft({
            [PROVIDER_KEY]: settings[PROVIDER_KEY] ?? "etl4lm",
            ...Object.fromEntries(keys.map((key) => [key, settings[key] ?? ""])),
        });
    }, [settings]);

    if (!settings) return <p className="text-text-3">{t("loading")}</p>;
    const provider = String(draft[PROVIDER_KEY] ?? "etl4lm");
    const external = provider !== LOCAL;
    const fields = PROVIDER_FIELDS[provider] ?? [];
    const set = (key: string, value: string) => setDraft((previous) => ({ ...previous, [key]: value }));

    const handleSave = handleUiRequest(async () => {
        // Only the chosen provider's fields are sent; the others keep their stored values.
        const shown = new Set([PROVIDER_KEY, ...fields.map((field) => field.key)]);
        const payload = Object.fromEntries(Object.entries(draft).filter(([key]) => shown.has(key)));
        await save(payload, fields.filter((field) => field.secret).map((field) => field.key));
        // AC-11: parse a sample file with what is now saved.
        setTest("running");
        try {
            setTest(await runParseTest());
        } catch (error) {
            setTest(null);
            throw error;
        }
    });

    return (
        <div className="flex flex-col gap-4" data-testid="onboarding-file-parsing">
            <Segmented
                options={[
                    { value: "builtin", label: t("parsing.builtin"), testId: "onboarding-parsing-builtin" },
                    { value: "external", label: t("parsing.external"), testId: "onboarding-parsing-external" },
                ]}
                value={external ? "external" : "builtin"}
                onChange={(value) => set(PROVIDER_KEY, value === "builtin" ? LOCAL : "etl4lm")}
            />
            <p className="text-sm text-text-3">{t(external ? "parsing.externalHint" : "parsing.builtinHint")}</p>
            {external && (
                <>
                    <label className="flex flex-col gap-1.5">
                        <span className="text-text-2">{t("parsing.service")}</span>
                        <Select
                            {...selectLabels}
                            aria-label={t("parsing.service")}
                            options={Object.keys(PROVIDER_FIELDS).map((value) => ({ value, label: PROVIDER_LABELS[value] }))}
                            value={provider}
                            onChange={(value) => value != null && set(PROVIDER_KEY, String(value))}
                        />
                    </label>
                    {fields.map((field) => (
                        <label key={field.key} className="flex flex-col gap-1.5">
                            <span className="text-text-2">{t(`parsing.fields.${field.key.split(".").pop()}`)}</span>
                            {field.secret ? (
                                <PasswordInput
                                    placeholder={t("settings.secretPlaceholder")}
                                    value={String(draft[field.key] ?? "")}
                                    onChange={(event) => set(field.key, event.target.value)}
                                />
                            ) : (
                                <Input
                                    value={String(draft[field.key] ?? "")}
                                    onChange={(event) => set(field.key, event.target.value)}
                                />
                            )}
                        </label>
                    ))}
                    {provider === "mineru_v4" && <p className="text-sm text-text-3">{t("parsing.mineruV4Key")}</p>}
                </>
            )}
            <div>
                <Button loading={saving || test === "running"} onClick={handleSave} data-testid="onboarding-parsing-save">
                    {t("save")}
                </Button>
            </div>
            {test === "running" && <p className="text-sm text-text-3" data-testid="onboarding-parse-running">{t("parsing.testing")}</p>}
            {test && test !== "running" && (
                <div className={`rounded-lg px-4 py-3 ${test.success ? "border border-border-base bg-bg-page" : "bg-warning-tint"}`} data-testid="onboarding-parse-result" data-success={test.success}>
                    <p className="font-medium">{test.success ? t("parsing.testOk", { provider: test.provider }) : t("parsing.testFailed")}</p>
                    <p className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all text-sm text-text-2">{test.success ? test.text : test.reason}</p>
                </div>
            )}
        </div>
    );
}
