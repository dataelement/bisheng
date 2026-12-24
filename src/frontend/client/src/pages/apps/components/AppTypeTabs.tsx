import { Tabs } from "@bisheng/ui";
import { Filled, Outlined } from "bisheng-icons";
import { useEffect } from "react";
import { useLocalize } from "~/hooks";
import { useAppRuntimeEnabled } from "~/hooks/useAppRuntimeEnabled";
import { APP_TYPE_FILTER_LABEL_KEY, type AppTypeFilter, appTypeFilters } from "../appTypes";
import type { AppTypeCounts } from "../hooks/useAppTypeCounts";

/**
 * One filled icon per kind, the same convention as the knowledge-space home tabs:
 * every tab carries an icon except "all types".
 *
 * The glyph is the SAME app-kind icon the cards wear, in its one-colour filled
 * form — `Filled.VibeApp` (hosted application), `Filled.WorkflowApp` (workflow),
 * `Filled.AssistantApp` (assistant). These three only exist from bisheng-icons
 * 0.2.41; the coloured form (`Colored.*`) is what the card avatars use.
 */
const APP_TYPE_TAB_ICONS: Partial<Record<AppTypeFilter, typeof Filled.VibeApp>> = {
  hosted: Filled.VibeApp,
  external: Outlined.Earth,
  assistant: Filled.AssistantApp,
  workflow: Filled.WorkflowApp,
};

interface AppTypeTabsProps {
  value: AppTypeFilter;
  onChange: (value: AppTypeFilter) => void;
  /** Per-kind totals, the knowledge-space tab badge. Omitted by surfaces that
   *  list a different population (the app square). */
  counts?: AppTypeCounts;
  className?: string;
}

export function AppTypeTabs({ value, onChange, counts, className }: AppTypeTabsProps) {
  const localize = useLocalize();
  const filters = appTypeFilters(useAppRuntimeEnabled());
  const activeKey = filters.includes(value) ? value : "all";

  useEffect(() => {
    if (activeKey !== value) onChange(activeKey);
  }, [activeKey, onChange, value]);

  const handleChange = (key: string) => {
    const filter = filters.find((item) => item === key);
    if (filter) onChange(filter);
  };

  return (
    <Tabs
      className={className}
      aria-label={localize("com_app.type_filter")}
      activeKey={activeKey}
      onChange={handleChange}
      items={filters.map((filter) => {
        // The tabs size their own icons (`[&_svg]:size-4`), so no size class here.
        const Icon = APP_TYPE_TAB_ICONS[filter];
        return {
          key: filter,
          icon: Icon ? <Icon aria-hidden /> : undefined,
          label: localize(APP_TYPE_FILTER_LABEL_KEY[filter]),
          // Badge hides a zero count on its own, so an empty kind reads as "—" free.
          badge: counts?.[filter],
        };
      })}
    />
  );
}
