import { Button, Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import { useLayoutEffect, useRef, useState } from 'react';
import type { SelectableSkill } from '~/api/linsight';
import useLocalize from '~/hooks/useLocalize';
import type { TaskModeSkill } from '~/store/linsight';
import { toggleSkill } from '../Linsight/Input/toggleSkill';

interface Props {
  skills: SelectableSkill[];
  selected: TaskModeSkill[];
  disabled: boolean;
  onChange: (next: TaskModeSkill[]) => void;
}

export function RecommendedSkills({ skills, selected, disabled, onChange }: Props) {
  const localize = useLocalize();
  const row = useRef<HTMLDivElement>(null);
  const lastClick = useRef(new Map<string, number>());
  const [more, setMore] = useState(false);
  const recommended = skills.filter((skill) => skill.recommended);

  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const update = () => setMore(el.scrollWidth - el.scrollLeft > el.clientWidth + 1);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    el.addEventListener('scroll', update);
    return () => {
      observer.disconnect();
      el.removeEventListener('scroll', update);
    };
  }, [skills]);

  if (!recommended.length) return null;
  return (
    <div className="dsh-recommended-skills mx-auto mt-3 px-4">
      <div
        role="group"
        aria-label={localize('com_skill_recommended')}
        ref={row}
        className="flex gap-2 overflow-x-auto py-1 [scrollbar-width:none]"
        style={more ? { maskImage: 'linear-gradient(to right, black calc(100% - 32px), transparent)' } : undefined}
      >
        {recommended.map((skill) => {
          const active = selected.some((item) => item.name === skill.name);
          return (
            <Tooltip key={skill.name} disabled={!skill.description}
              content={<span className="line-clamp-2 max-w-64 whitespace-normal">{skill.description}</span>}>
              <Button
                type="button"
                variant="outlined"
                color={active ? 'primary' : 'default'}
                className="max-w-full shrink-0 rounded-full aria-pressed:bg-primary/10"
                aria-pressed={active}
                disabled={disabled}
                onClick={() => {
                  const now = Date.now();
                  const previous = lastClick.current.get(skill.name);
                  if (previous !== undefined && now - previous < 300) return;
                  lastClick.current.set(skill.name, now);
                  onChange(toggleSkill(selected, skill));
                }}
              >
                <Outlined.Skill size={16} />
                <span className="truncate">{skill.display_name || skill.name}</span>
              </Button>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}
