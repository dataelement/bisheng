import { toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { getOnboardingSettings, patchOnboardingSettings, type OnboardingSettings } from "@/controllers/API/onboarding";

const SETTINGS_KEY = ["onboarding", "settings"] as const;

/** Values in `draft` that differ from what is stored; an empty secret means "keep the stored one". */
export function changedSettings(stored: OnboardingSettings, draft: OnboardingSettings, secrets: string[] = []) {
    return Object.fromEntries(
        Object.entries(draft).filter(([key, value]) =>
            secrets.includes(key) ? value !== "" && value != null : value !== stored[key],
        ),
    );
}

/** Stored guide settings plus a save that writes only the changed keys through PATCH /onboarding/settings. */
export function useGuideSettings() {
    const { t } = useTranslation("onboarding");
    const queryClient = useQueryClient();
    const [saving, setSaving] = useState(false);
    const { data } = useQuery({ queryKey: SETTINGS_KEY, queryFn: getOnboardingSettings });

    const save = async (draft: OnboardingSettings, secrets: string[] = []) => {
        const updates = changedSettings(data ?? {}, draft, secrets);
        if (!Object.keys(updates).length) {
            toast.show({ type: "info", message: t("settings.unchanged") });
            return;
        }
        setSaving(true);
        try {
            await patchOnboardingSettings(updates);
            await queryClient.invalidateQueries(SETTINGS_KEY);
            toast.show({ type: "success", message: t("settings.saved") });
        } finally {
            setSaving(false);
        }
    };
    return { settings: data, saving, save };
}
