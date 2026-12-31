import { useLayoutEffect, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Switch, Tag } from '@bisheng/ui';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { showsDefaultOn, type ToolGroupMatch } from './catalog';
import { ToolGroupIcon } from './ToolGroupIcon';

/** Lists up to this size render every row; a longer one is virtualized (AC-32). */
export const CAPABILITY_LIST_VIRTUALIZE_AFTER = 200;
const ROW_HEIGHT = 65;

interface CapabilityRowProps {
  match: ToolGroupMatch;
  pending: boolean;
  onSelect: (id: string) => void;
  onToggle: (id: number, enabled: boolean) => void;
}

export function CapabilityRow({ match: { group, matchedTools }, pending, onSelect, onToggle }: CapabilityRowProps) {
  const localize = useLocalize();
  const t = (key: string, options?: { names: string }) => localize(`com_capability_center.${key}`, options);
  const enabled = group.availability_enabled;
  const separator = t('name_separator');
  const line = matchedTools
    ? t('includes', { names: matchedTools.join(separator) })
    : group.description || group.tools.map(tool => tool.name).join(separator);
  return <li className="relative flex min-w-0 w-full items-center gap-4 border-b-[0.5px] border-border-base px-2 py-3 transition-colors hover:bg-fill-1">
    <button type="button" aria-label={group.name} onClick={() => onSelect(group.id)}
      className="absolute inset-0 rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500" />
    <ToolGroupIcon group={group} />
    <div className="pointer-events-none min-w-0 flex-1">
      <div className="flex min-w-0 items-center gap-1.5">
        <h3 className={cn('min-w-0 truncate text-body font-medium', enabled ? 'text-text-1' : 'text-text-3')}>{group.name}</h3>
        {showsDefaultOn(group.usage_mode, group.availability_explicit) && <Tag size="small" className="shrink-0">{t('default_on')}</Tag>}
      </div>
      <p className="mt-0.5 truncate text-caption text-text-3">{line}</p>
    </div>
    <Switch size="small" className="relative z-[1] shrink-0" checked={enabled}
      loading={pending}
      disabled={pending}
      aria-label={`${t('allow_in_chat')}: ${group.name}`}
      onCheckedChange={next => onToggle(group.resource_id, next)} />
  </li>;
}

interface CapabilityListProps {
  items: ToolGroupMatch[];
  pendingIds: ReadonlySet<number>;
  /** The page's scrolling element; long lists are virtualized against it. */
  scrollElement: HTMLElement | null;
  onSelect: (id: string) => void;
  onToggle: (id: number, enabled: boolean) => void;
}

export function CapabilityList({ items, pendingIds, scrollElement, onSelect, onToggle }: CapabilityListProps) {
  const list = useRef<HTMLUListElement>(null);
  const virtual = items.length > CAPABILITY_LIST_VIRTUALIZE_AFTER;
  // The skill list may sit above this one in the same scroller ("All" tab) and
  // change height as it loads, so the offset is re-read after every render; the
  // state only changes when the offset moves, so it settles in one pass.
  const [scrollMargin, setScrollMargin] = useState(0);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- intentionally runs after every render (see above)
  useLayoutEffect(() => {
    if (!virtual || !list.current || !scrollElement) return;
    const top = list.current.getBoundingClientRect().top - scrollElement.getBoundingClientRect().top + scrollElement.scrollTop;
    if (Math.abs(top - scrollMargin) > 1) setScrollMargin(top);
  });
  const virtualizer = useVirtualizer({
    count: virtual ? items.length : 0,
    getScrollElement: () => scrollElement,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
    scrollMargin,
  });
  const virtualItems = virtual ? virtualizer.getVirtualItems() : null;
  const rows = virtualItems ? virtualItems.map(entry => items[entry.index]) : items;
  const paddingTop = virtualItems?.length ? virtualItems[0].start - scrollMargin : 0;
  const paddingBottom = virtualItems?.length ? virtualizer.getTotalSize() - (virtualItems[virtualItems.length - 1].end - scrollMargin) : 0;
  return <ul ref={list} className="flex min-w-0 w-full flex-col">
    {paddingTop > 0 && <li aria-hidden style={{ height: paddingTop }} />}
    {rows.map(match => <CapabilityRow key={match.group.id} match={match} pending={pendingIds.has(match.group.resource_id)}
      onSelect={onSelect} onToggle={onToggle} />)}
    {paddingBottom > 0 && <li aria-hidden style={{ height: paddingBottom }} />}
  </ul>;
}
