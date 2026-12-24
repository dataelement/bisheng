import { ReferenceStateHint } from '@/components/bs-comp/formFields/ReferenceStateHint';
import { useAssistantStore } from '@/store/assistantStore';
import { isNumberDraftWithinBounds } from '@/utils/fieldValidation';
import { Input } from '@bisheng/ui';
import { useTranslation } from 'react-i18next';
import { AppHint } from '../../../components/AppHint';
import ModelSelect from '../ModelSelect';
import Temperature from '../Temperature';

interface ModelFieldProps {
    invalid?: boolean;
}

/** The model is required, so its selector is never folded away. */
export function ModelField({ invalid }: ModelFieldProps) {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const missing = !!invalid && !assistantState.model_name;
    // The self-check opens this section by `data-state`; it is always open.
    return <div className="px-2 pb-1" data-testid="assistant-model-section" data-state="open">
        <ModelSelect
            assistantId={String(assistantState.id)}
            value={assistantState.model_name}
            invalid={missing}
            onChange={model_name => dispatchAssistant('setting', { model_name: model_name ?? undefined })}
        />
        {missing && <p className="mt-1 text-caption text-danger">{t('build.modelRequired')}</p>}
        <ReferenceStateHint states={assistantState.reference_states?.filter(row => row.target_type === 'model' && row.target_id === String(assistantState.model_name))} />
    </div>;
}

export function ModelParameters() {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    return <div className="space-y-4">
        <div>
            <p className="text-body text-text-2">{t('build.temperature')}</p>
            <Temperature value={assistantState.temperature ?? 1} onChange={temperature => dispatchAssistant('setting', { temperature })} />
        </div>
        <div>
            <div className="flex items-center gap-1 text-body text-text-2">
                <label htmlFor="assistant-max-token">{t('build.maxToken')}</label>
                <AppHint content={t('build.maxTokenTip')} />
            </div>
            <Input id="assistant-max-token" type="number" min={0} className="mt-2" value={assistantState.max_token}
                onChange={event => {
                    if (!isNumberDraftWithinBounds(event.currentTarget.value, { min: 0 })) return;
                    dispatchAssistant('setting', { max_token: Number(event.target.value) });
                }} />
        </div>
    </div>;
}
