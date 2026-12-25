import { Button, Cascader, type CascaderOption, type CascaderPath } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { getAssistantRuntimeModels, type AssistantRuntimeScope } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { MODEL_CASCADER_PANEL_CLASS } from './modelOptions';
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
    const groups = new Map<string, CascaderOption>();
    const paths = new Map<string, CascaderPath>();
    for (const row of data?.candidates ?? []) {
        if (row.id == null || String(row.id) === '' || paths.has(String(row.id))) continue;
        const provider = `provider:${row.provider_id ?? row.provider_name?.trim() ?? 'unknown'}`;
        if (!groups.has(provider)) groups.set(provider, { value: provider, label: row.provider_name?.trim() || t('assistantRuntime.unknownProvider'), children: [] });
        groups.get(provider)!.children!.push({ value: String(row.id), label: row.name });
        paths.set(String(row.id), [provider, String(row.id)]);
    }
    const selected = value == null || value === '' ? null : String(value);
    const current = data?.current;
    if (selected && !paths.has(selected)) {
        groups.set('configured', { value: 'configured', label: t('assistantRuntime.configured'), children: [
            { value: selected, label: current?.id === selected ? current.name : isLoading ? t('bench.loading') : selected, disabled: true },
        ] });
        paths.set(selected, ['configured', selected]);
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
        <Cascader {...labels} className="nodrag w-full" panelClassName={MODEL_CASCADER_PANEL_CLASS} loading={isLoading} disabled={Boolean(error)} status={status} showSearch
            backLabel={t('back')} searchPlaceholder={t('build.selectModel')}
            options={[...groups.values()]}
            value={selected ? paths.get(selected) : null} onChange={path => { if (path?.length === 2) onChange(String(path[1])); }}
            placeholder={t('build.selectModel')} aria-label={t('build.selectModel')} />
        {current?.id === selected && !current.valid && <p role="alert" className="text-body-sm text-danger">{t('references.unavailable')}</p>}
    </div>;
}
