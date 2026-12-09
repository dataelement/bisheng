import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { getModelListApi } from "@/controllers/API/finetune";
import SystemModelConfig from "@/pages/ModelPage/manage/SystemModelConfig";
import { MODEL_LIST_KEY } from "./StepModels";

/** Step 3 (AC-10): the system-model tabs as they are; each tab saves on its own. */
export function StepDefaultModels() {
    const { t } = useTranslation("onboarding");
    const [tab, setTab] = useState<string>();
    // "Cancel" in a tab discards its edits: remount the tabs so they reload the saved values.
    const [version, setVersion] = useState(0);
    const { data } = useQuery({ queryKey: MODEL_LIST_KEY, queryFn: getModelListApi });

    // The tabs null out stored model ids whose options are missing, so wait for the list.
    if (!data) return <p className="text-text-3">{t("loading")}</p>;
    return (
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
    );
}
