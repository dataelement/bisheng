import { ComposerSubmenu } from './ComposerSubmenu';
import { Outlined } from 'bisheng-icons';
import { SkillSelector } from '~/components/Linsight/Input/SkillSelector';
import { useLocalize } from '~/hooks';
import type { TaskModeSkill } from '~/store/linsight';

interface Props {
    selected: TaskModeSkill[];
    disabled: boolean;
    onChange: (skills: TaskModeSkill[]) => void;
}

/** Skill selection shares the existing enterprise list and multi-select state. */
export function ChatSkillSelector({ selected, disabled, onChange }: Props) {
    const localize = useLocalize();
    return (
        <ComposerSubmenu label={localize('com_linsight_add_skill')}
            icon={<Outlined.Skill size={16} />} disabled={disabled}>
            <SkillSelector selected={selected} onChange={onChange} />
        </ComposerSubmenu>
    );
}
