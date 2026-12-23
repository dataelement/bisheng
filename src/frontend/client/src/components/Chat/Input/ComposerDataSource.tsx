import { useContext, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Database } from 'lucide-react';
import { Outlined } from 'bisheng-icons';
import { getSelectableDataSources } from '~/api/dataSource';
import { ComposerMenuText } from '~/components/ui/ComposerMenuText';
import { DropdownMenuItem } from '~/components/ui/DropdownMenu';
import { useLocalize } from '~/hooks';
import type { ConversationDataSource } from '~/hooks/useConversationDataSource';
import { ComposerMenuContext, ComposerSubmenu } from './ComposerSubmenu';

export const DATA_SOURCE_PAGE = 'data-source';

interface ComposerDataSourceProps {
  value: ConversationDataSource | null;
  onChange: (value: ConversationDataSource | null) => void;
  disabled?: boolean;
}

/** The "Data source" row of the add menu. People without any usable data source never see it (AC-69). */
export function ComposerDataSource({ value, onChange, disabled }: ComposerDataSourceProps) {
  const localize = useLocalize();
  const { page } = useContext(ComposerMenuContext);
  const { data = [], isLoading } = useQuery({ queryKey: ['selectableDataSources'], queryFn: getSelectableDataSources });
  if (!data.length) {
    // The chip of a chosen source opens this page directly, also after the right to use it was taken away.
    return page === DATA_SOURCE_PAGE ? (
      <p role="status" className="px-2 py-1.5 text-body-sm text-text-3">{localize(isLoading ? 'com_ui_loading' : 'com_list_no_results')}</p>
    ) : null;
  }
  return (
    <ComposerSubmenu label={localize('dshChat.dataSource')} icon={<Database size={16} />}
      description={localize('dshChat.dataSourceDescription')} disabled={disabled} pageId={DATA_SOURCE_PAGE}>
      <DataSourcePicker sources={data} value={value} onChange={onChange} />
    </ComposerSubmenu>
  );
}

function DataSourcePicker({ sources, value, onChange }: Omit<ComposerDataSourceProps, 'disabled'> & {
  sources: Awaited<ReturnType<typeof getSelectableDataSources>>;
}) {
  const localize = useLocalize();
  const [keyword, setKeyword] = useState('');
  const query = keyword.trim().toLowerCase();
  const rows = sources.filter((item) => `${item.name}\n${item.description}`.toLowerCase().includes(query));
  const searchLabel = localize('dshChat.searchDataSource');
  return (
    <div className="dsh-command-picker">
      <input className="dsh-command-picker-search" role="searchbox" data-composer-picker-search
        aria-label={searchLabel} placeholder={searchLabel} value={keyword}
        onChange={(event) => setKeyword(event.target.value)} />
      <div className="dsh-command-picker-list">
        {!rows.length && <p role="status" className="px-2 py-1.5 text-body-sm text-text-3">{localize('com_list_no_results')}</p>}
        {rows.map(({ id, name, description }) => {
          const checked = value?.id === id;
          return (
            <DropdownMenuItem key={id} className="dsh-command-picker-row" role="menuitemradio" aria-label={name}
              aria-checked={checked} onSelect={() => onChange(checked ? null : { id, name })}>
              <ComposerMenuText name={name} description={description} />
              {checked && <Outlined.Check size={14} className="ml-auto shrink-0 text-text-1" aria-hidden />}
            </DropdownMenuItem>
          );
        })}
      </div>
    </div>
  );
}
