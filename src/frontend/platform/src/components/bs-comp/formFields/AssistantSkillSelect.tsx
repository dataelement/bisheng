import { Select } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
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
    const { data, isLoading, error } = useQuery({
        queryKey: ['assistant-runtime-skills', scope],
        queryFn: () => getAssistantRuntimeSkills(scope),
        onError: showApiError,
    });
    const choices = new Map((data?.candidates ?? []).filter(row => row.skill_id != null && String(row.skill_id) !== '').map(row => [String(row.skill_id), row]));
    value.forEach(row => { if (!choices.has(String(row.skill_id))) choices.set(String(row.skill_id), row); });
    return <div className="space-y-2">
        <Select {...labels} className="w-full" multiple showSearch loading={isLoading} disabled={Boolean(error)}
            options={[...choices].map(([id, skill]) => ({
                value: id, label: `${skill.name} · ${t(skill.kind === 'personal' ? 'assistantRuntime.personalSkill' : 'assistantRuntime.sharedSkill')} #${id}`,
            }))}
            value={value.map(row => String(row.skill_id))}
            onChange={ids => onChange(ids.map(id => choices.get(String(id))).filter((item): item is SkillBinding => item != null))}
            aria-label={t('assistantRuntime.skills')} placeholder={t('assistantRuntime.selectSkills')} />
        <p className="text-body-sm text-text-3">{t('assistantRuntime.skillsHelp')}</p>
    </div>;
}
