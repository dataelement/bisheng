import { Button, Tooltip } from '@bisheng/ui';
import { useLayoutEffect, useRef, useState, type PointerEvent } from 'react';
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
  const drag = useRef<{ id: number; x: number; scrollLeft: number } | null>(null);
  const suppressClick = useRef(false);
  const [dragging, setDragging] = useState(false);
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

  function handlePointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    suppressClick.current = false;
    if (event.pointerType !== 'mouse') return;
    const el = event.currentTarget;
    if (el.scrollWidth <= el.clientWidth) return;
    drag.current = { id: event.pointerId, x: event.clientX, scrollLeft: el.scrollLeft };
  }

  function handlePointerMove(event: PointerEvent<HTMLDivElement>) {
    const start = drag.current;
    if (!start || event.pointerId !== start.id) return;
    const delta = event.clientX - start.x;
    if (!suppressClick.current) {
      if (Math.abs(delta) < 6) return;
      // Preserve normal button clicks until the pointer crosses the drag threshold.
      suppressClick.current = true;
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(true);
    }
    event.currentTarget.scrollLeft = start.scrollLeft - delta;
  }

  function endDrag(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.id !== event.pointerId) return;
    drag.current = null;
    setDragging(false);
  }

  if (!recommended.length) return null;
  return (
    <div className="dsh-recommended-skills mx-auto mt-3 px-4">
      <div
        role="group"
        aria-label={localize('com_skill_recommended')}
        ref={row}
        data-dragging={dragging}
        className="group flex select-none gap-2 overflow-x-auto px-4 py-1 [scrollbar-width:none] data-[dragging=true]:cursor-grabbing"
        style={more ? { maskImage: 'linear-gradient(to right, black calc(100% - 32px), transparent)' } : undefined}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onLostPointerCapture={endDrag}
        onPointerLeave={(event) => { if (!suppressClick.current) endDrag(event); }}
        onClickCapture={(event) => {
          if (event.detail > 0 && suppressClick.current) {
            event.preventDefault();
            event.stopPropagation();
          }
        }}
      >
        {recommended.map((skill) => {
          const active = selected.some((item) => item.name === skill.name);
          return (
            <Tooltip key={skill.name} disabled={!skill.description}
              content={<span className="line-clamp-2 max-w-64 whitespace-normal">{skill.description}</span>}>
              <Button
                type="button"
                variant={active ? 'filled' : 'outlined'}
                color={active ? 'primary' : 'default'}
                size="small"
                className="max-w-full shrink-0 border px-3 aria-pressed:border-transparent group-data-[dragging=true]:cursor-grabbing"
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
                <span className="truncate">{skill.display_name || skill.name}</span>
              </Button>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}
