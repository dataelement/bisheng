import { Button, Skeleton, SkeletonGroup, Switch, Tag, Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import type { ReactNode } from 'react';
import type { SkillRecord } from '~/components/Skills/types';
import { useLocalize } from '~/hooks';
import { DemoTag } from '~/mock/demo/DemoTag';
import { cn } from '~/utils';
import { MODULE_HOME_GROUPS } from '~/components/ModuleHome';
import { showsDefaultOn } from '~/pages/capabilities/catalog';

export type SkillSort = 'recent' | 'name';

/** Enterprise skills shown on the 全部 tab, so the tools below them stay within reach. */
const OVERVIEW_LIMIT = 8;

/** Enterprise sample rows are keyed by name (the id is derived); personal ones by id. */
const byName = (left: SkillRecord, right: SkillRecord) => left.displayName.localeCompare(right.displayName);

function updatedAt(skill: SkillRecord): number {
  const parsed = Date.parse(skill.updatedAt);
  return Number.isNaN(parsed) ? 0 : parsed;
}

/** Newest change first. A shared timestamp keeps the later row ahead. */
const byRecent = (left: SkillRecord, right: SkillRecord) => {
  const delta = updatedAt(right) - updatedAt(left);
  return delta !== 0 ? delta : right.id - left.id;
};

interface SkillRowProps {
  skill: SkillRecord;
  /** Ids of skills whose toggle is being saved. Only those rows show a spinner;
   *  every other switch stays usable. */
  pendingIds?: ReadonlySet<number>;
  onSelect: (skill: SkillRecord) => void;
  onToggle: (skill: SkillRecord, enabled: boolean) => void;
}

function SkillRow({ skill, pendingIds, onSelect, onToggle }: SkillRowProps) {
  const pending = pendingIds?.has(skill.id) ?? false;
  const localize = useLocalize();
  const switchLabel = `${localize('com_capability_center.allow_in_chat')}: ${skill.displayName}`;

  return (
    <li className="relative flex w-full items-center gap-4 border-b-[0.5px] border-border-base px-2 py-3 transition-colors hover:bg-fill-1">
      {/* The row's one action — open the details — covers the whole row; the switch sits
          above it. Update and delete live in the details. */}
      <button
        type="button"
        onClick={() => onSelect(skill)}
        aria-label={`${localize('com_skill_center_details')}: ${skill.displayName}`}
        className="absolute inset-0 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500"
      />
      <span className="flex size-10 shrink-0 items-center justify-center rounded-lg border-[0.5px] border-border-base bg-white text-text-2">
        <Outlined.Skill className="size-[18px]" />
      </span>
      <div className="pointer-events-none min-w-0 flex-1">
        <div className="flex min-w-0 items-center gap-1.5">
          <h3 className={cn('min-w-0 truncate text-body font-medium', skill.enabled ? 'text-text-1' : 'text-text-3')}>
            {skill.displayName}
          </h3>
          <DemoTag id={String(skill.id)} className="shrink-0" />
          {showsDefaultOn(skill.usageMode, skill.availabilityExplicit) && (
            <Tag size="small" className="shrink-0">{localize('com_capability_center.default_on')}</Tag>
          )}
        </div>
        <p className="mt-0.5 truncate text-caption text-text-3">
          {skill.description}
        </p>
      </div>
      {(
        <Tooltip disabled={!skill.shadowed} content={localize('com_skill_center_shadowed')}>
          <span className="relative z-[1] inline-flex shrink-0">
            <Switch
              size="small" checked={skill.enabled}
              loading={pending}
              disabled={pending || skill.shadowed}
              aria-label={switchLabel}
              onCheckedChange={(enabled) => onToggle(skill, enabled)}
            />
          </span>
        </Tooltip>
      )}
    </li>
  );
}

interface SkillGroupProps {
  title: string;
  count: number;
  children: ReactNode;
}

/** A titled section of the page; the tools section uses it too. */
export function SkillGroup({ title, count, children }: SkillGroupProps) {
  return (
    <section className="flex w-full flex-col">
      <h2 className="flex items-center gap-1.5 px-2 pb-2 text-body-sm font-medium text-text-1">
        {title}
        <span className="font-normal text-text-3">· {count}</span>
      </h2>
      {children}
    </section>
  );
}

interface SkillListProps extends Omit<SkillRowProps, 'skill'> {
  /** Already filtered by the search keyword. */
  skills: SkillRecord[];
  sort: SkillSort;
  createdCount?: number;
  providedCount?: number;
  /** 全部 tab: show only the first enterprise skills, with a button that calls this for the rest. */
  onShowAll?: () => void;
  /** Shown under 我创建的 while it is empty (and nothing is being searched for). */
  createdEmptyHint?: ReactNode;
}

/**
 * 我的技能 as one list in two groups — what the user made, then what the enterprise gave
 * this account — so "every skill I can use" reads top to bottom in one place. Rows are
 * dense on purpose: name and one line of description; the group title says where it is from.
 * Clicking a row opens its details.
 */
export function SkillList({ skills, sort, createdCount, providedCount, onShowAll, createdEmptyHint, ...rowProps }: SkillListProps) {
  const localize = useLocalize();
  const compare = sort === 'name' ? byName : byRecent;
  const created = skills.filter((skill) => skill.source === 'personal').sort(compare);
  const provided = skills.filter((skill) => skill.source === 'platform').sort(compare);
  const total = providedCount ?? provided.length;
  const cut = onShowAll !== undefined && provided.length > OVERVIEW_LIMIT;

  return (
    <div className={cn(MODULE_HOME_GROUPS, 'flex w-full flex-col gap-6')}>
      {(created.length > 0 || createdEmptyHint) && (
        <SkillGroup title={localize('com_skill_center_group_created')} count={createdCount ?? created.length}>
          {created.length > 0 ? (
            <ul className="flex w-full flex-col">
              {created.map((skill) => <SkillRow key={skill.id} skill={skill} {...rowProps} />)}
            </ul>
          ) : (
            createdEmptyHint
          )}
        </SkillGroup>
      )}
      {provided.length > 0 && (
        <SkillGroup title={localize('com_skill_center_group_platform')} count={total}>
          <ul className="flex w-full flex-col">
            {(cut ? provided.slice(0, OVERVIEW_LIMIT) : provided).map((skill) => <SkillRow key={skill.id} skill={skill} {...rowProps} />)}
          </ul>
          {cut && (
            <Button color="default" variant="text" size="medium" className="mt-1 self-start" onClick={onShowAll}>
              {localize('com_skill_center_show_all', { count: total })}<Outlined.Right />
            </Button>
          )}
        </SkillGroup>
      )}
    </div>
  );
}

/** First-load placeholder, same footprint as the real rows. */
export function SkillListSkeleton() {
  const localize = useLocalize();
  return (
    <SkeletonGroup label={localize('com_skill_center_loading')} className="flex w-full flex-col">
      {Array.from({ length: 6 }, (_, item) => (
        <div key={item} className="flex items-center gap-3 border-b-[0.5px] border-border-base px-2 py-3">
          <Skeleton width={40} height={40} radius={8} />
          <div className="flex min-w-0 flex-1 flex-col gap-2">
            <Skeleton width="60%" height={14} />
            <Skeleton width="80%" />
          </div>
        </div>
      ))}
    </SkeletonGroup>
  );
}
