import { Button, Select } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { getAssistantRuntimeModels, type AssistantRuntimeScope } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { useSelectLabels } from './useSelectLabels';

interface AssistantModelSelectProps {
    scope: AssistantRuntimeScope;
    value?: string | number | null;
    onChange: (value: string | null) => void;
    defaultFirst?: boolean;
    status?: 'default' | 'error';
}

export function AssistantModelSelect({ scope, value, onChange, defaultFirst = false, status = 'default' }: AssistantModelSelectProps) {
    const { t } = useTranslation();
    const labels = useSelectLabels();
    const { data, isLoading, error, refetch } = useQuery({
        queryKey: ['assistant-runtime-models', scope],
        queryFn: () => getAssistantRuntimeModels(scope),
        onError: showApiError,
    });
    const options = (data?.candidates ?? []).filter(row => row.id != null && String(row.id) !== '').map(row => ({
        value: String(row.id), label: row.name,
    }));
    const selected = value == null || value === '' ? null : String(value);
    const current = data?.current;
    if (selected && !options.some(row => row.value === selected)) {
        options.push({ value: selected, label: current?.id === selected ? current.name : selected });
    }
    const initial = useRef<string | null>(null);
    const first = data?.candidates.find(row => row.id != null && String(row.id) !== '')?.id;
    useEffect(() => {
        if (defaultFirst && !selected && first && initial.current !== first) {
            initial.current = first;
            onChange(first);
        }
    }, [defaultFirst, selected, first, onChange]);

    return <div className="space-y-2">
        {error != null && <div role="alert">{t('flow:modelLoadFailed')} <Button variant="text" onClick={() => void refetch()}>{t('flow:retryModelLoad')}</Button></div>}
        <Select {...labels} className="w-full" loading={isLoading} disabled={Boolean(error)} status={status}
            options={options.map(row => ({ ...row, disabled: !data?.candidates.some(candidate => String(candidate.id) === row.value) }))}
            value={selected} onChange={item => onChange(item == null ? null : String(item))}
            placeholder={t('build.selectModel')} aria-label={t('build.selectModel')} />
        {current?.id === selected && !current.valid && <p role="alert" className="text-body-sm text-danger">{t('references.unavailable')}</p>}
    </div>;
}
