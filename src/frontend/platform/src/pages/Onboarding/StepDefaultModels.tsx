import { Segmented } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { getModelListApi } from "@/controllers/API/finetune";
import { DailyChatConfig } from "@/pages/BuildPage/bench/DailyChatConfig";
import SystemModelConfig from "@/pages/ModelPage/manage/SystemModelConfig";
import { MODEL_LIST_KEY } from "./StepModels";

/**
 * Step 3 (AC-10): the system-model tabs as they are, plus the workbench daily-chat settings.
 * MDL-013 (required) fails until the daily-chat settings are saved once (decision 2026-12-10).
 */
export function StepDefaultModels() {
    const { t } = useTranslation("onboarding");
    const [part, setPart] = useState<"models" | "workbench">("models");
    const [tab, setTab] = useState<string>();
    // "Cancel" in a tab discards its edits: remount the tabs so they reload the saved values.
    const [version, setVersion] = useState(0);
    const { data } = useQuery({ queryKey: MODEL_LIST_KEY, queryFn: getModelListApi });

    // The tabs null out stored model ids whose options are missing, so wait for the list.
    if (!data) return <p className="text-text-3">{t("loading")}</p>;
    return (
        <div className="flex flex-col gap-4">
            <Segmented
                options={[
                    { value: "models", label: t("defaults.models"), testId: "onboarding-defaults-models" },
                    { value: "workbench", label: t("defaults.workbench"), testId: "onboarding-defaults-workbench" },
                ]}
                value={part}
                onChange={(value) => setPart(value as "models" | "workbench")}
            />
            {part === "models" ? (
                <div className="rounded-xl border border-border-base bg-bg-page" data-testid="onboarding-default-models">
                    <SystemModelConfig
                        key={version}
                        embedded
                        data={data}
                        defaultTab={tab}
                        onTabChange={setTab}
                        onBack={() => setVersion((value) => value + 1)}
                    />
                </div>
            ) : (
                <>
                    <p className="text-sm text-text-3">{t("defaults.workbenchHint")}</p>
                    <div className="rounded-xl border border-border-base bg-bg-page" data-testid="onboarding-workbench">
                        <DailyChatConfig />
                    </div>
                </>
            )}
        </div>
    );
}
