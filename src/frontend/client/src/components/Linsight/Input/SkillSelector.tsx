import { sameSkill, toggleSkill } from './toggleSkill';
/**
 * F035 Track H: multi-select list of enabled skills, rendered inside the
 * "+" menu's "Add Skill" submenu. Data: GET /api/v1/linsight/skill/selectable
 * (enabled skills only, plain login auth). Selections become references in the
 * composer; only checked skills are sent with the submission. Supports keyword
 * search over display name + description.
 */
import { Loader2 } from 'lucide-react';
import { Outlined } from 'bisheng-icons';
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { getSelectableSkills, pickerSkills } from '~/api/linsight';
import { DropdownMenuItem } from '~/components/ui';
import { ComposerMenuText } from '~/components/ui/ComposerMenuText';
import { StateView } from '@bisheng/ui';

import { useLocalize } from '~/hooks';
import type { TaskModeSkill } from '~/store/linsight';

interface SkillSelectorProps {
    selected: TaskModeSkill[];
    onChange: (skills: TaskModeSkill[]) => void;
}

interface SkillRowProps {
    skill: TaskModeSkill;
    isChecked: boolean;
    onToggle: (skill: TaskModeSkill) => void;
}

function CommandSkillRow({ skill, isChecked, onToggle }: SkillRowProps) {
    return (
        <DropdownMenuItem
            className="dsh-command-picker-row"
            role="menuitemcheckbox"
            aria-checked={isChecked}
            onSelect={(event) => {
                event.preventDefault();
                onToggle(skill);
            }}
        >
            <ComposerMenuText name={skill.display_name} description={skill.description} />
            {isChecked && <Outlined.Check size={14} className="ml-auto shrink-0 text-text-1" aria-hidden />}
        </DropdownMenuItem>
    );
}

export function SkillSelector({ selected, onChange }: SkillSelectorProps) {
    const localize = useLocalize();
    const [keyword, setKeyword] = useState('');
    // Pruning the selection belongs to the layout's useSkillPreferences.
    const { data: rows, isFetching } = useQuery({
        queryKey: ['linsightSelectableSkills'],
        queryFn: getSelectableSkills,
        refetchOnWindowFocus: false,
        staleTime: 0,
        refetchOnReconnect: false,
    });
    const skills = useMemo(() => pickerSkills(rows ?? []), [rows]);

    const filtered = useMemo(() => {
        const kw = keyword.trim().toLowerCase();
        if (!kw) return skills;
        return skills.filter(
            (s) =>
                (s.display_name || '').toLowerCase().includes(kw) ||
                (s.description || '').toLowerCase().includes(kw),
        );
    }, [skills, keyword]);

    const handleToggle = (skill: TaskModeSkill) => onChange(toggleSkill(selected, skill));

    return (
        <div className="dsh-command-picker">
            <input
                className="dsh-command-picker-search"
                role="searchbox"
                data-composer-picker-search
                aria-label={localize('com_linsight_skill_search')}
                placeholder={localize('com_linsight_skill_search')}
                value={keyword}
                onChange={(event) => setKeyword(event.target.value)}
            />
            <div className="dsh-command-picker-list">
                {isFetching && skills.length === 0 ? (
                    <div className="flex justify-center py-4">
                        <Loader2 size={16} className="animate-spin text-text-3" />
                    </div>
                ) : filtered.length === 0 ? (
                    <StateView size="inline" title={localize('com_linsight_skill_empty')} />
                ) : filtered.map((skill) => (
                    <CommandSkillRow
                        key={skill.id ?? skill.name}
                        skill={skill}
                        isChecked={selected.some((item) => sameSkill(item, skill))}
                        onToggle={handleToggle}
                    />
                ))}
            </div>
        </div>
    );
}
