import { Button, Select, Tag } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { assistantRuntimeSkillsQueryKey, getAssistantRuntimeSkills, type AssistantRuntimeScope, type SkillBinding } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { useSelectLabels } from './useSelectLabels';

interface AssistantSkillSelectProps {
    scope: AssistantRuntimeScope;
    value: SkillBinding[];
    onChange: (value: SkillBinding[]) => void;
    invalidIds?: string[];
}

export function AssistantSkillSelect({ scope, value, onChange, invalidIds = [] }: AssistantSkillSelectProps) {
    const { t } = useTranslation();
    const labels = useSelectLabels();
    const isWorkflow = scope.node_id !== undefined;
    const [open, setOpen] = useState(false);
    const triggerRef = useRef<HTMLDivElement>(null);
    useEffect(() => {
        if (!open || !isWorkflow) return;
        const trigger = triggerRef.current;
        const canvas = trigger?.closest<HTMLElement>('.react-flow');
        if (!trigger || !canvas) return;
        // Capture canvas clicks before panning consumes them; portaled options stay open.
        const handleCanvasPointerDown = (event: PointerEvent) => {
            if (event.target instanceof Node && !trigger.contains(event.target)) setOpen(false);
        };
        canvas.addEventListener('pointerdown', handleCanvasPointerDown, true);
        return () => canvas.removeEventListener('pointerdown', handleCanvasPointerDown, true);
    }, [open, isWorkflow]);
    const { data, isLoading, isFetching, error, refetch } = useQuery({
        queryKey: [...assistantRuntimeSkillsQueryKey, scope],
        queryFn: () => getAssistantRuntimeSkills(scope),
        onError: showApiError,
    });
    const loadingChoices = isLoading || (open && isFetching);
    const unavailable = new Set([
        ...invalidIds,
        ...(data?.selected ?? []).filter(row => row.status !== 'enabled').map(row => String(row.skill_id)),
    ]);
    const candidates = error || loadingChoices ? [] : data?.candidates ?? [];
    const choices = new Map(candidates.filter(row => row.skill_id != null && String(row.skill_id) !== '' && !unavailable.has(String(row.skill_id))).map(row => [String(row.skill_id), row]));
    const retained = value.filter(row => !choices.has(String(row.skill_id)));
    const handleOpenChange = (next: boolean) => {
        setOpen(next);
        if (next) void refetch({ cancelRefetch: false });
    };
    const skillLabel = (skill: SkillBinding) => `${skill.name} · ${t(skill.kind === 'personal' ? 'assistantRuntime.personalSkill' : 'assistantRuntime.sharedSkill')} #${skill.skill_id}`;
    return <div className="space-y-2">
        {error != null && <div role="alert">{t('assistantRuntime.skillLoadFailed')} <Button variant="text" onClick={() => void refetch()}>{t('flow:retryModelLoad')}</Button></div>}
        {retained.length > 0 && <div className="space-y-2">
            <p className="text-body-sm text-text-3">{t(error || loadingChoices ? 'assistantRuntime.configured' : 'assistantRuntime.retainedSkills')}</p>
            <div className="flex flex-wrap gap-2">{retained.map(skill => <Tag key={skill.skill_id} closable closeLabel={labels.removeLabel}
                color={unavailable.has(String(skill.skill_id)) ? 'danger' : 'default'}
                onClose={() => onChange(value.filter(row => row.skill_id !== skill.skill_id))}>
                {skillLabel(skill)}{unavailable.has(String(skill.skill_id)) ? ` · ${t('references.unavailable')}` : ''}
            </Tag>)}</div>
        </div>}
        <div ref={triggerRef}>
            <Select {...labels} className={isWorkflow ? 'nodrag w-full' : 'w-full'} multiple showSearch loading={loadingChoices} disabled={Boolean(error)}
                open={open} onOpenChange={handleOpenChange}
                panelClassName={isWorkflow ? 'w-[360px] max-w-[calc(100vw-16px)]' : undefined}
                options={[...choices].map(([id, skill]) => ({
                    value: id, label: skillLabel(skill),
                }))}
                status={value.some(row => unavailable.has(String(row.skill_id))) ? 'error' : 'default'}
                value={value.filter(row => choices.has(String(row.skill_id))).map(row => String(row.skill_id))}
                onChange={ids => onChange([...retained, ...ids.map(id => choices.get(String(id))).filter((item): item is SkillBinding => item != null)])}
                aria-label={t('assistantRuntime.skills')} placeholder={t('assistantRuntime.selectSkills')} />
        </div>
        {value.some(row => unavailable.has(String(row.skill_id))) && <p role="alert" className="text-body-sm text-danger">{t('references.unavailable')}</p>}
        <p className="text-body-sm text-text-3">{t(isWorkflow ? 'flow:node.agent.skillsHelp' : 'assistantRuntime.skillsHelp')}</p>
    </div>;
}
