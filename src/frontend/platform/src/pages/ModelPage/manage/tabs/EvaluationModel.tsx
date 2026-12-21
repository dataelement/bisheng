import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, toast } from '@bisheng/ui';

import { Label } from "@/components/bs-ui/label";

import { getEvaluationModelEnvelope, updateEvaluationModelConfig } from "@/controllers/API/finetune";
import { showApiError } from "@/controllers/request";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ModelSelect } from "./KnowledgeModel";

import { useSystemConfigEnvelope } from "../useSystemConfigEnvelope";

export default function EvaluationModel({ llmOptions, onBack }) {
    const { t } = useTranslation('model')
    const [selectedModel, setSelectedModel] = useState(null);
    const [saving, setSaving] = useState(false);
    const { config, loading, reload } =
        useSystemConfigEnvelope<any>(getEvaluationModelEnvelope)

    useEffect(() => {
        if (config) setSelectedModel(config.model_id)
    }, [config]);

    const handleModelChange = (val: any) => {
        setSelectedModel(val)
    }


    const handleSave = async () => {
        if (saving) return;
        if (!selectedModel) {
            return toast.show({ type: 'error', message: String(t('model.defaultEvaluationFeature') + t('bs:required')) })
        }
        const data = {
            model_id: selectedModel
        };
        setSaving(true);
        try {
            await updateEvaluationModelConfig(data);
            toast.show({ type: 'success', message: String(t('model.saveSuccess') ?? '') });
            await reload();
        } catch (error) {
            showApiError(error);
        } finally {
            setSaving(false);
        }
    };

    if (loading) return <div className="absolute w-full h-full top-0 left-0 flex justify-center items-center z-10 bg-[rgba(255,255,255,0.6)] dark:bg-blur-shared">
        <LoadingState size="page" />
    </div>

    return (
        <div className="max-w-[520px] mx-auto">
            <div className="mt-10">
                <Label className="bisheng-label">
                    {t('model.defaultEvaluationFeature')}<span className="text-red-500 text-xs">*</span>
                </Label>
                <ModelSelect
                    close
                    label={''}
                    value={selectedModel}
                    options={llmOptions}
                    onChange={handleModelChange}
                />
            </div>
            <div className="mt-10 text-center space-x-6">
                <Button variant="outlined" onClick={onBack} color="default">{t('model.cancel')}</Button>
                <Button disabled={saving || !config} onClick={handleSave} data-testid="system-model-save-evaluation">{t('model.save')}</Button>
            </div>
        </div>
    );
}
