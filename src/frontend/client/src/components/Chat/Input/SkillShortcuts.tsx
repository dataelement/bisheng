import { useQuery } from '@tanstack/react-query';
import { useRef, useState, type MouseEvent, type PointerEvent } from 'react';
import { getSelectableSkills } from '~/api/linsight';
import { Button } from '~/components/ui';
import { useLocalize } from '~/hooks';
import type { TaskModeSkill } from '~/store/linsight';
import { cn } from '~/utils';

const shortcutNames = ['bisheng-xlsx', 'bisheng-pptx', 'bisheng-docx'];
const dragThreshold = 5;

interface SkillShortcutsProps {
    selected: TaskModeSkill[];
    disabled: boolean;
    onToggle: (skill: TaskModeSkill) => void;
}

interface ScrollDrag {
    pointerId: number;
    startX: number;
    startScrollLeft: number;
    dragging: boolean;
}

export function SkillShortcuts({ selected, disabled, onToggle }: SkillShortcutsProps) {
    const localize = useLocalize();
    const { data: skills = [] } = useQuery({
        queryKey: ['linsightSelectableSkills'],
        queryFn: getSelectableSkills,
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
    });
    const dragRef = useRef<ScrollDrag | null>(null);
    const suppressClick = useRef(false);
    const [dragging, setDragging] = useState(false);
    const enabledSkills = new Map(skills.map((skill) => [skill.name, skill]));
    const shortcuts = shortcutNames.flatMap((name) => {
        const skill = enabledSkills.get(name);
        return skill ? [skill] : [];
    });

    const handlePointerDown = (event: PointerEvent<HTMLDivElement>) => {
        suppressClick.current = false;
        const row = event.currentTarget;
        if (event.pointerType !== 'mouse' || event.button !== 0 || row.scrollWidth <= row.clientWidth) return;
        dragRef.current = {
            pointerId: event.pointerId,
            startX: event.clientX,
            startScrollLeft: row.scrollLeft,
            dragging: false,
        };
    };

    const handlePointerMove = (event: PointerEvent<HTMLDivElement>) => {
        const drag = dragRef.current;
        if (!drag || event.pointerId !== drag.pointerId) return;
        const delta = event.clientX - drag.startX;
        if (!drag.dragging) {
            if (Math.abs(delta) < dragThreshold) return;
            drag.dragging = true;
            suppressClick.current = true;
            event.currentTarget.setPointerCapture(event.pointerId);
            setDragging(true);
        }
        event.currentTarget.scrollLeft = drag.startScrollLeft - delta;
    };

    const handlePointerEnd = (event: PointerEvent<HTMLDivElement>) => {
        if (dragRef.current?.pointerId !== event.pointerId) return;
        dragRef.current = null;
        setDragging(false);
    };

    const handleClickCapture = (event: MouseEvent<HTMLDivElement>) => {
        // Keyboard activation has no click count. Only swallow the drag's mouse click.
        if (!suppressClick.current || event.detail === 0) return;
        suppressClick.current = false;
        event.preventDefault();
        event.stopPropagation();
    };

    if (!shortcuts.length) return null;

    return (
        <div
            role="group"
            aria-label={localize('com_linsight_add_skill')}
            className={cn(
                'no-scrollbar mx-3 mt-3 flex min-w-0 select-none gap-2 overflow-x-auto p-0.5',
                dragging && 'cursor-grabbing [&_button]:cursor-grabbing',
            )}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerEnd}
            onPointerCancel={handlePointerEnd}
            onLostPointerCapture={handlePointerEnd}
            onPointerLeave={(event) => {
                if (!dragRef.current?.dragging) handlePointerEnd(event);
            }}
            onClickCapture={handleClickCapture}
        >
            {shortcuts.map((skill) => {
                const active = selected.some((item) => item.name === skill.name);
                return (
                    <Button
                        key={skill.name}
                        type="button"
                        size="medium"
                        color={active ? 'primary' : 'default'}
                        variant={active ? 'filled' : 'outlined'}
                        className="shrink-0"
                        aria-pressed={active}
                        disabled={disabled}
                        onClick={() => onToggle(skill)}
                    >
                        {skill.display_name}
                    </Button>
                );
            })}
        </div>
    );
}
