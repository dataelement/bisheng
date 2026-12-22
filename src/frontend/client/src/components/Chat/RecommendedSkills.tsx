import { Button, Tooltip } from '@bisheng/ui';
import { useQueryClient } from '@tanstack/react-query';
import { Outlined } from 'bisheng-icons';
import { useLayoutEffect, useRef, useState, type PointerEvent } from 'react';
import type { SelectableSkill } from '~/api/linsight';
import { setSkillAvailability } from '~/api/skillCenter';
import useLocalize from '~/hooks/useLocalize';
import { useToastContext } from '~/Providers';
import { NotificationSeverity } from '~/common';
import type { TaskModeSkill } from '~/store/linsight';
import { sameSkill, toggleSkill } from '../Linsight/Input/toggleSkill';
import { SELECTABLE_SKILLS_KEY } from './Input/useSkillPreferences';

interface Props {
  skills: SelectableSkill[];
  selected: TaskModeSkill[];
  disabled: boolean;
  onChange: (next: TaskModeSkill[]) => void;
}

export function RecommendedSkills({ skills, selected, disabled, onChange }: Props) {
  const localize = useLocalize();
  const queryClient = useQueryClient();
  const { showToast } = useToastContext();
  const row = useRef<HTMLDivElement>(null);
  const lastClick = useRef(new Map<string, number>());
  const drag = useRef<{ id: number; x: number; scrollLeft: number } | null>(null);
  const suppressClick = useRef(false);
  const [dragging, setDragging] = useState(false);
  const [maskImage, setMaskImage] = useState<string>();
  const recommended = skills.filter((skill) => skill.recommended);

  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const update = () => {
      const left = el.scrollLeft > 1;
      const right = el.scrollWidth - el.scrollLeft > el.clientWidth + 1;
      const start = left ? 'transparent, black 32px' : 'black';
      const end = right ? 'black calc(100% - 32px), transparent' : 'black';
      setMaskImage(left || right ? `linear-gradient(to right, ${start}, ${end})` : undefined);
    };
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

  /**
   * A recommended skill the user has not turned on: turn it on and select it
   * (AC-33). The cache row is marked enabled before the selection changes,
   * because the layout prunes selected skills that are not turned on.
   */
  async function handleEnable(skill: SelectableSkill) {
    if (skill.id == null) return;
    const markEnabled = (enabled: boolean) => queryClient.setQueryData<SelectableSkill[]>(SELECTABLE_SKILLS_KEY,
      (rows) => rows?.map((row) => (sameSkill(row, skill) ? { ...row, enabled } : row)));
    const before = selected.filter((item) => item.name !== skill.name);
    await queryClient.cancelQueries(SELECTABLE_SKILLS_KEY);
    markEnabled(true);
    onChange(toggleSkill(before, skill));
    try {
      await setSkillAvailability(skill.id, true);
    } catch {
      markEnabled(false);
      onChange(selected);
      showToast?.({ message: localize('com_skill_recommended_enable_failed'), severity: NotificationSeverity.ERROR });
      return;
    }
    void queryClient.invalidateQueries(SELECTABLE_SKILLS_KEY);
    void queryClient.invalidateQueries(['skill-center']);
    void queryClient.invalidateQueries(['capability-center']);
    showToast?.({ message: localize('com_skill_recommended_enabled', { 0: skill.display_name || skill.name }), severity: NotificationSeverity.SUCCESS });
  }

  if (!recommended.length) return null;
  return (
    <div className="dsh-recommended-skills mx-auto mt-3 w-full px-4">
      <div
        role="group"
        aria-label={localize('com_skill_recommended')}
        ref={row}
        data-dragging={dragging}
        className="group flex select-none gap-3 overflow-x-auto py-1 [scrollbar-width:none] data-[dragging=true]:cursor-grabbing"
        style={{ maskImage }}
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
          const active = selected.some((item) => sameSkill(item, skill));
          return (
            <Tooltip key={skill.id ?? skill.name} disabled={!skill.description}
              content={<span className="line-clamp-2 max-w-64 whitespace-normal">{skill.description}</span>}>
              <Button
                type="button"
                variant="filled"
                color={active ? 'primary' : 'default'}
                size="small"
                className="max-w-full shrink-0 h-auto rounded-full px-4 py-1 group-data-[dragging=true]:cursor-grabbing"
                aria-pressed={active}
                disabled={disabled}
                onClick={() => {
                  const now = Date.now();
                  const previous = lastClick.current.get(skill.name);
                  if (previous !== undefined && now - previous < 300) return;
                  lastClick.current.set(skill.name, now);
                  if (skill.enabled === false) void handleEnable(skill);
                  else onChange(toggleSkill(selected, skill));
                }}
              >
                <Outlined.Skill size={14} className="shrink-0" aria-hidden="true" focusable="false" />
                <span className="truncate">{skill.display_name || skill.name}</span>
              </Button>
            </Tooltip>
          );
        })}
      </div>
    </div>
  );
}
