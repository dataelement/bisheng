import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Outlined } from 'bisheng-icons';
import { DropdownMenuItem } from '~/components/ui/DropdownMenu';
import { ComposerMenuText } from '~/components/ui/ComposerMenuText';
import { useLocalize } from '~/hooks';
import { isToolGroupEnabled, labelForGroup, type AgentToolSelection, type AvailableToolGroup } from './AgentToolSelector';

/** Lists up to this size render every row; a longer one is virtualized (AC-32). */
export const TOOL_MENU_VIRTUALIZE_AFTER = 100;
const ROW_HEIGHT = 34;

interface ComposerToolPickerProps {
  availableTools: AvailableToolGroup[];
  selection: Pick<AgentToolSelection, 'isChecked' | 'toggle'>;
  disabled?: boolean;
}

export function ComposerToolPicker({ availableTools, selection, disabled }: ComposerToolPickerProps) {
  const localize = useLocalize();
  // localize changes identity every render; cache labels by data and language only.
  const { i18n } = useTranslation();
  const [keyword, setKeyword] = useState('');
  const searchLabel = localize('com_nav_tool_search');
  const query = keyword.trim().toLowerCase();
  const options = useMemo(() => availableTools.map((group) => {
    const label = labelForGroup(group, localize);
    return { group, label, available: isToolGroupEnabled(group), text: `${label}\n${group.description ?? ''}`.toLowerCase() };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- localize is unstable; language is the real input
  }), [availableTools, i18n.language]);
  const visible = useMemo(() => (query ? options.filter(({ text }) => text.includes(query)) : options), [options, query]);

  const list = useRef<HTMLDivElement>(null);
  const virtual = visible.length > TOOL_MENU_VIRTUALIZE_AFTER;
  const virtualizer = useVirtualizer({
    count: virtual ? visible.length : 0,
    getScrollElement: () => list.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
  });
  // Enter clicks the first mounted row, so a new keyword starts from the top.
  useEffect(() => {
    if (virtual) virtualizer.scrollToIndex(0);
    else if (list.current) list.current.scrollTop = 0;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- only a keyword change resets the scroll
  }, [query]);

  if (availableTools.length === 0) {
    return <div className="dsh-command-picker">
      <p role="status" className="px-2 py-1.5 text-body-sm text-text-3">{localize('dshChat.toolsEmpty')}</p>
    </div>;
  }

  const items = virtual ? virtualizer.getVirtualItems() : null;
  const rows = items ? items.map((item) => visible[item.index]) : visible;
  const paddingTop = items?.length ? items[0].start : 0;
  const paddingBottom = items?.length ? virtualizer.getTotalSize() - items[items.length - 1].end : 0;

  return (
    <div className="dsh-command-picker">
      <input
        className="dsh-command-picker-search"
        role="searchbox"
        data-composer-picker-search
        aria-label={searchLabel}
        placeholder={searchLabel}
        value={keyword}
        onChange={(event) => setKeyword(event.target.value)}
      />
      <div ref={list} className="dsh-command-picker-list">
        {visible.length === 0 && <p role="status" className="px-2 py-1.5 text-body-sm text-text-3">{localize('com_list_no_results')}</p>}
        {paddingTop > 0 && <div aria-hidden style={{ height: paddingTop }} />}
        {rows.map(({ group, label, available }) => {
          const checked = available && selection.isChecked(group.id);
          return (
            <DropdownMenuItem
              key={group.id}
              className="dsh-command-picker-row"
              role="menuitemcheckbox"
              aria-label={label}
              aria-checked={checked}
              disabled={disabled || !available}
              onSelect={(event) => {
                event.preventDefault();
                selection.toggle(group);
              }}
            >
              <ComposerMenuText name={label} description={group.description} />
              {checked && <Outlined.Check size={14} className="ml-auto shrink-0 text-text-1" aria-hidden />}
            </DropdownMenuItem>
          );
        })}
        {paddingBottom > 0 && <div aria-hidden style={{ height: paddingBottom }} />}
      </div>
    </div>
  );
}
