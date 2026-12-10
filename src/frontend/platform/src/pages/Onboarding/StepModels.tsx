import { Button, Tag, toast } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { getModelListApi } from "@/controllers/API/finetune";
import ModelConfig from "@/pages/ModelPage/manage/ModelConfig";
import type { ModelProvider } from "@/pages/ModelPage/manage/ModelProviderRow";
import { modelsReady } from "./guideFlow";

// Saving a provider probes each model in the background (backend 30s timeout per probe).
const PROBE_POLL_MS = 3000;
const PROBE_WINDOW_MS = 45000;
const STATUS_UNKNOWN = 2;
export const MODEL_LIST_KEY = ["onboarding", "models"] as const;

const STATUS_TAG = { 0: "success", 1: "danger" } as const;

interface StepModelsProps {
    onReadyChange: (ready: boolean) => void;
}

/** Step 2 (AC-09): the model-management form in its embedded form, plus each model's call result. */
export function StepModels({ onReadyChange }: StepModelsProps) {
    const { t } = useTranslation("onboarding");
    const [editingId, setEditingId] = useState<number | null>(null);
    const [probeUntil, setProbeUntil] = useState(0);
    const [probeStart, setProbeStart] = useState(0);
    const { data: servers = [], refetch, dataUpdatedAt } = useQuery<ModelProvider[]>({
        queryKey: MODEL_LIST_KEY,
        queryFn: getModelListApi,
        refetchInterval: probeUntil ? PROBE_POLL_MS : false,
    });

    useEffect(() => {
        onReadyChange(modelsReady(servers));
        const probing = servers.some((server) => server.models.some((model) => model.status === STATUS_UNKNOWN));
        // Only a list fetched after the save can say the probes are done; the cached list from
        // before the save has no probing model and would stop the polling at once.
        const fresh = dataUpdatedAt > probeStart;
        if (probeUntil && ((fresh && !probing) || Date.now() > probeUntil)) setProbeUntil(0);
    }, [servers, probeUntil, probeStart, dataUpdatedAt, onReadyChange]);

    const handleGetName = (name: string) => {
        const taken = servers.filter((server) => server.name.startsWith(name)).length;
        return taken ? `${name} ${taken + 1}` : name;
    };

    if (editingId !== null)
        return (
            <div className="relative h-[calc(100vh-120px)] rounded-xl border border-border-base bg-bg-page">
                <ModelConfig
                    embedded
                    id={editingId}
                    onGetName={handleGetName}
                    onBack={() => setEditingId(null)}
                    onBerforSave={(id, name) => servers.some((server) => server.name === name && server.id !== id)}
                    onAfterSave={(message) => {
                        toast.show({ type: "success", message: String(message ?? "") });
                        setProbeStart(Date.now());
                        setProbeUntil(Date.now() + PROBE_WINDOW_MS);
                        void refetch();
                    }}
                />
            </div>
        );

    return (
        <div className="flex flex-col gap-4" data-testid="onboarding-models">
            <div>
                <Button onClick={() => setEditingId(-1)} data-testid="onboarding-add-provider">
                    {t("models.add")}
                </Button>
            </div>
            {!servers.length && <p className="text-text-3">{t("models.empty")}</p>}
            {servers.map((server) => (
                <div key={server.id} className="rounded-xl border border-border-base bg-bg-page p-4">
                    <div className="flex items-center gap-2">
                        <span className="flex-1 font-medium">{server.name}</span>
                        <Button size="small" variant="link" onClick={() => setEditingId(server.id)}>
                            {t("models.edit")}
                        </Button>
                    </div>
                    {server.models.map((model) => (
                        <div key={model.id} className="flex flex-wrap items-center gap-3 border-t border-fill-2 py-2 text-sm" data-testid="onboarding-model-row" data-status={model.status}>
                            <span className="min-w-0 flex-1 truncate">{model.model_name}</span>
                            <span className="w-24 text-text-3">{model.model_type}</span>
                            <Tag size="small" dot color={STATUS_TAG[model.status as 0 | 1] ?? "default"}>
                                {t(`models.status.${model.status === 0 ? "ok" : model.status === 1 ? "bad" : probeUntil ? "checking" : "unknown"}`)}
                            </Tag>
                            {model.status === 1 && model.remark && (
                                <span className="basis-full text-text-3">{model.remark}</span>
                            )}
                        </div>
                    ))}
                </div>
            ))}
        </div>
    );
}
