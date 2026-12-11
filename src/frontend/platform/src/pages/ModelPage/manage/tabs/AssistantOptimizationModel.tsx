import { Button, Select, toast } from '@bisheng/ui';
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toGroupedModelOptions, type ModelProviderNode } from '@/components/bs-comp/formFields/modelOptions';
import { useSelectLabels } from '@/components/bs-comp/formFields/useSelectLabels';
import { getAssistantModelEnvelope, updateAssistantModelConfig } from '@/controllers/API/finetune';
import { showApiError } from '@/controllers/request';
import { useSystemConfigEnvelope } from '../useSystemConfigEnvelope';

interface AssistantOptimizationModelProps {
    options: ModelProviderNode[];
}
type OptimizationConfig = { auto_llm?: { model_id?: string | number | null; [key: string]: unknown } };

export function AssistantOptimizationModel({ options }: AssistantOptimizationModelProps) {
    const { t } = useTranslation('model');
    const labels = useSelectLabels();
    const { config, loading, error, reload } = useSystemConfigEnvelope<OptimizationConfig>(getAssistantModelEnvelope);
    const [value, setValue] = useState<string | null>(null);
    const [saving, setSaving] = useState(false);
    useEffect(() => { setValue(config?.auto_llm?.model_id == null ? null : String(config.auto_llm.model_id)); }, [config]);
    const handleSave = async () => {
        if (saving || !value) return;
        setSaving(true);
        try {
            // This setting stays in its original assistant_llm.auto_llm slot.
            await updateAssistantModelConfig({ auto_llm: { ...config?.auto_llm, model_id: value } });
            toast.show({ type: 'success', message: t('model.saveSuccess') });
            await reload();
        } catch (cause) { showApiError(cause); }
        finally { setSaving(false); }
    };
    return <section className="space-y-2" data-testid="system-model-assistant-optimization">
        <div className="bisheng-label">{t('model.assistantAutoOptimizationModel')}</div>
        <div className="flex items-center gap-4">
            <Select {...labels} className="min-w-0 flex-1" loading={loading} disabled={saving || Boolean(error)}
                options={toGroupedModelOptions(options, value, t('references.unavailable', { ns: 'bs' }))}
                value={value} onChange={next => setValue(next == null ? null : String(next))}
                aria-label={t('model.assistantAutoOptimizationModel')} placeholder={t('build.selectModel', { ns: 'bs' })} />
            <Button variant="outlined" color="default" disabled={loading || Boolean(error) || !value} loading={saving} onClick={() => void handleSave()}>
                {t('model.saveOptimizationModel')}
            </Button>
        </div>
    </section>;
}
