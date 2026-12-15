import { Select } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getAssistantRuntimeSkills, type AssistantRuntimeScope, type SkillBinding } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { useSelectLabels } from './useSelectLabels';

interface AssistantSkillSelectProps {
    scope: AssistantRuntimeScope;
    value: SkillBinding[];
    onChange: (value: SkillBinding[]) => void;
}

export function AssistantSkillSelect({ scope, value, onChange }: AssistantSkillSelectProps) {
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
    const { data, isLoading, error } = useQuery({
        queryKey: ['assistant-runtime-skills', scope],
        queryFn: () => getAssistantRuntimeSkills(scope),
        onError: showApiError,
    });
    const choices = new Map((data?.candidates ?? []).filter(row => row.skill_id != null && String(row.skill_id) !== '').map(row => [String(row.skill_id), row]));
    value.forEach(row => { if (!choices.has(String(row.skill_id))) choices.set(String(row.skill_id), row); });
    return <div className="space-y-2">
        <div ref={triggerRef}>
            <Select {...labels} className={isWorkflow ? 'nodrag w-full' : 'w-full'} multiple showSearch loading={isLoading} disabled={Boolean(error)}
                open={open} onOpenChange={setOpen}
                panelClassName={isWorkflow ? 'w-[360px] max-w-[calc(100vw-16px)]' : undefined}
                options={[...choices].map(([id, skill]) => ({
                    value: id, label: `${skill.name} · ${t(skill.kind === 'personal' ? 'assistantRuntime.personalSkill' : 'assistantRuntime.sharedSkill')} #${id}`,
                }))}
                value={value.map(row => String(row.skill_id))}
                onChange={ids => onChange(ids.map(id => choices.get(String(id))).filter((item): item is SkillBinding => item != null))}
                aria-label={t('assistantRuntime.skills')} placeholder={t('assistantRuntime.selectSkills')} />
        </div>
        <p className="text-body-sm text-text-3">{t(isWorkflow ? 'flow:node.agent.skillsHelp' : 'assistantRuntime.skillsHelp')}</p>
    </div>;
}
