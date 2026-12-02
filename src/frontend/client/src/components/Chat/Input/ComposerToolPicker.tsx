import { useState } from 'react';
import { Outlined } from 'bisheng-icons';
import { DropdownMenuItem } from '~/components/ui/DropdownMenu';
import { ComposerMenuText } from '~/components/ui/ComposerMenuText';
import { useLocalize } from '~/hooks';
import { isToolGroupEnabled, labelForGroup, type AgentToolSelection, type AvailableToolGroup } from './AgentToolSelector';

interface ComposerToolPickerProps {
  availableTools: AvailableToolGroup[];
  selection: Pick<AgentToolSelection, 'isChecked' | 'toggle'>;
  disabled?: boolean;
  showWebSearch?: boolean;
  webSearchActive?: boolean;
  onWebSearchChange?: (active: boolean) => void;
}

export function ComposerToolPicker({
  availableTools, selection, disabled, showWebSearch, webSearchActive, onWebSearchChange,
}: ComposerToolPickerProps) {
  const localize = useLocalize();
  const [keyword, setKeyword] = useState('');
  const searchLabel = localize('com_nav_tool_search');
  const query = keyword.trim().toLowerCase();
  const options = availableTools.map((group) => {
    const available = isToolGroupEnabled(group);
    return {
      key: `tool:${group.id}`,
      label: labelForGroup(group, localize),
      description: group.description,
      checked: available && selection.isChecked(group.id),
      disabled: disabled || !available,
      toggle: () => selection.toggle(group),
    };
  });
  if (showWebSearch) {
    options.push({
      key: 'web-search',
      label: localize('com_tools_web_search'),
      description: localize('dshChat.searchDescription'),
      checked: Boolean(webSearchActive),
      disabled: Boolean(disabled),
      toggle: () => onWebSearchChange?.(!webSearchActive),
    });
  }
  const visible = options.filter(({ label, description }) =>
    label.toLowerCase().includes(query) || description?.toLowerCase().includes(query),
  );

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
      <div className="dsh-command-picker-list">
        {visible.length === 0 && <p role="status" className="px-2 py-1.5 text-body-sm text-text-3">{localize('com_list_no_results')}</p>}
        {visible.map(({ key, label, description, checked, disabled, toggle }) => (
          <DropdownMenuItem
            key={key}
            className="dsh-command-picker-row"
            role="menuitemcheckbox"
            aria-label={label}
            aria-checked={checked}
            disabled={disabled}
            onSelect={(event) => {
              event.preventDefault();
              toggle();
            }}
          >
            <ComposerMenuText name={label} description={description} />
            {checked && <Outlined.Check size={14} className="ml-auto shrink-0 text-text-1" aria-hidden />}
          </DropdownMenuItem>
        ))}
      </div>
    </div>
  );
}
