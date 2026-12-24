import { SearchInput } from '@bisheng/ui';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ExpandableSearchField } from '~/components/ui/ExpandableSearchField';
import { useLocalize, useMediaQuery } from '~/hooks';

interface AppSearchBarProps {
  query: string;
  onSearch: (value: string) => void;
  square?: boolean;
  /** Debounce delay in ms, default 300 */
  debounceMs?: number;
}

/** Breakpoint aligned with app center header `max-[576px]` — mobile uses always-expanded search */
const APP_SEARCH_MOBILE_MQ = '(max-width: 576px)';

/**
 * 应用中心 / 探索页搜索：桌面端可收起图标搜索；移动端始终展开全宽 + 防抖。
 */
export function AppSearchBar({ query, onSearch, square = false, debounceMs = 300 }: AppSearchBarProps) {
  const localize = useLocalize();
  const isMobileLayout = useMediaQuery(APP_SEARCH_MOBILE_MQ);
  const [localValue, setLocalValue] = useState(query);
  const timerRef = useRef<ReturnType<typeof setTimeout>>();

  useEffect(() => {
    setLocalValue(query);
  }, [query]);

  const debouncedSearch = useCallback(
    (val: string) => {
      if (timerRef.current) clearTimeout(timerRef.current);
      timerRef.current = setTimeout(() => {
        onSearch(val);
      }, debounceMs);
    },
    [onSearch, debounceMs],
  );

  useEffect(
    () => () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    },
    [],
  );

  const handleChange = (val: string) => {
    setLocalValue(val);
    if (val === '') {
      if (timerRef.current) clearTimeout(timerRef.current);
      onSearch('');
      return;
    }
    debouncedSearch(val);
  };

  if (square && isMobileLayout) {
    return (
      <SearchInput
        className="mx-auto w-full max-w-[480px]"
        data-testid="app-search"
        value={localValue}
        onChange={(event) => handleChange(event.target.value)}
        placeholder={localize('com_app_search_placeholder')}
        aria-label={localize('com_app_search_by_name')}
        clearLabel={localize('com_ui_clear')}
      />
    );
  }

  return (
    <ExpandableSearchField
      alwaysExpanded={isMobileLayout}
      showClearButton
      value={localValue}
      onChange={handleChange}
      data-testid="app-search"
      placeholder={localize('com_app_search_placeholder')}
      titleWhenCollapsed={localize('com_app_search_by_name')}
      expandedWidthClassName={
        isMobileLayout ? 'w-full min-w-0' : 'w-[220px]'
      }
    />
  );
}
