import { Outlined } from 'bisheng-icons';
import type { ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { useLocalize } from '~/hooks';
import { squarePath } from '~/pages/square/squarePaths';
import { useSquareTypes } from '~/pages/square/useSquareTypes';
import type { WorkbenchNavSection } from '../useWorkbenchNavLinks';
import { useWorkbenchNavLinks } from '../useWorkbenchNavLinks';

type SidebarEntryId = Exclude<WorkbenchNavSection, 'home'> | 'square' | 'capabilities';

export interface SidebarEntry {
  id: SidebarEntryId;
  to: string;
  icon: ReactNode;
  label: string;
  active: boolean;
}

/** Default row order of the module area; 首页 is the 新建对话 row above it. */
const MODULE_ORDER: Exclude<WorkbenchNavSection, 'home'>[] = ['knowledge', 'apps'];

/** Keep secondary entries in 更多 even when a primary entry is unavailable. */
export function splitSidebarEntries(entries: SidebarEntry[]) {
  const isSecondary = (entry: SidebarEntry) => entry.id === 'channel' || entry.id === 'capabilities';
  return { shown: entries.filter((entry) => !isSecondary(entry)), more: entries.filter(isSecondary) };
}

/** Available primary and secondary entries shared by the web sidebar and desktop host. */
export function useSidebarEntries(): SidebarEntry[] {
  const localize = useLocalize();
  const { pathname } = useLocation();
  const { links } = useWorkbenchNavLinks();
  const hasSquare = useSquareTypes().length > 0;

  const entries = MODULE_ORDER.flatMap((section): SidebarEntry[] => {
    const link = links.find((item) => item.section === section);
    return link ? [{ id: section, to: link.to, icon: link.icon, label: link.label, active: link.isActive }] : [];
  });
  if (hasSquare) {
    entries.push({
      id: 'square',
      to: squarePath,
      icon: <Outlined.Binoculars />,
      label: localize('com_workbench_sidebar.square'),
      active: pathname.startsWith(squarePath),
    });
  }

  const channel = links.find((link) => link.section === 'channel');
  if (channel) {
    entries.push({ id: 'channel', to: channel.to, icon: channel.icon, label: channel.label, active: channel.isActive });
  }
  if (links.some((link) => link.section === 'home' && !link.to.startsWith('/menu-unavailable'))) {
    entries.push({
      id: 'capabilities',
      to: '/capabilities',
      icon: <Outlined.Newspaper />,
      label: localize('com_capability_center.title'),
      active: pathname.startsWith('/capabilities'),
    });
  }
  return entries;
}
