import { Alert, Button, InputNumber, Switch } from "@bisheng/ui";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { handleUiRequest } from "@/controllers/request";
import type { OnboardingSettings } from "@/controllers/API/onboarding";
import { useGuideSettings } from "./useGuideSettings";

const SWITCHES = ["use_captcha", "env.enable_registration"] as const;
const NUMBERS = [
    "password_conf.password_valid_period",
    "password_conf.max_error_times",
    "password_conf.login_error_time_window",
] as const;

function Row({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
    return (
        <div className="flex items-center gap-4 border-b border-fill-2 py-3 last:border-b-0">
            <div className="min-w-0 flex-1">
                <div>{title}</div>
                <div className="text-sm text-text-3">{hint}</div>
            </div>
            {children}
        </div>
    );
}

/** Step 6 (AC-13): captcha, self-registration and password policy, with their current values. */
export function StepSecurity() {
    const { t } = useTranslation("onboarding");
    const { settings, saving, save } = useGuideSettings();
    const [draft, setDraft] = useState<OnboardingSettings>({});

    useEffect(() => {
        if (!settings) return;
        // A key missing from the stored config means the backend default: off / 0 (no limit).
        setDraft(
            Object.fromEntries([
                ...SWITCHES.map((key) => [key, Boolean(settings[key])]),
                ...NUMBERS.map((key) => [key, Number(settings[key] ?? 0)]),
            ]),
        );
    }, [settings]);

    if (!settings) return <p className="text-text-3">{t("loading")}</p>;
    const set = (key: string, value: boolean | number) => setDraft((previous) => ({ ...previous, [key]: value }));
    const label = (key: string) => key.replace(/\./g, "_");

    return (
        <div className="flex flex-col gap-4" data-testid="onboarding-security">
            <div className="rounded-xl border border-border-base bg-bg-page px-5 py-1">
                {SWITCHES.map((key) => (
                    <Row key={key} title={t(`security.${label(key)}`)} hint={t(`security.${label(key)}_hint`)}>
                        <Switch
                            aria-label={t(`security.${label(key)}`)}
                            checked={Boolean(draft[key])}
                            onCheckedChange={(checked) => set(key, checked)}
                            data-testid={`onboarding-security-${label(key)}`}
                        />
                    </Row>
                ))}
                {NUMBERS.map((key) => (
                    <Row key={key} title={t(`security.${label(key)}`)} hint={t(`security.${label(key)}_hint`)}>
                        <InputNumber
                            className="w-28"
                            aria-label={t(`security.${label(key)}`)}
                            min={0}
                            precision={0}
                            value={Number(draft[key] ?? 0)}
                            onChange={(value) => set(key, value ?? 0)}
                        />
                    </Row>
                ))}
            </div>
            <Alert type="warning" description={t("security.lockNotice")} />
            <div>
                <Button loading={saving} onClick={handleUiRequest(() => save(draft))} data-testid="onboarding-security-save">
                    {t("save")}
                </Button>
            </div>
        </div>
    );
}
