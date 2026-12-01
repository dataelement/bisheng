import { useEffect } from 'react';
import { useGetBsConfig } from '~/hooks/queries/data-provider';
import { useLocalize } from '~/hooks';
import { workbenchBranding } from '~/components/Chat/workbenchBranding';
import { useLocation } from 'react-router-dom';
import { isDesktopEmbedded } from '~/components/Chat/desktopEmbedding';
import { PROCUREMENT_PATH } from '~/components/zhgyl/procurementPath';
import { useProcurementCenterAccess } from '~/components/zhgyl/ProcurementCenterGate';
import { useDesktopNavigation } from '~/components/Chat/useDesktopNavigation';
import { useDesktopAppearance } from '~/components/Chat/useDesktopAppearance';
import { useWorkbenchNavLinks } from './useWorkbenchNavLinks';
import { splitSidebarEntries, useSidebarEntries } from './WorkbenchSidebar/useSidebarEntries';
import { sidebarChatEntry } from './WorkbenchSidebar/sidebarChatEntry';
import { usePersonalTokenEnabled } from '~/hooks/useVersionManagementEnabled';
import { useDesktopLocale } from './useDesktopLocale';

/** The web app owns grants, labels and ordering; the host owns desktop navigation chrome. */
export function DesktopShellBridge() {
  useDesktopNavigation();
  useDesktopAppearance();
  useDesktopLocale();
  const { pathname, search } = useLocation();
  const { data: bsConfig } = useGetBsConfig();
  const localize = useLocalize();
  const aiAccess = usePersonalTokenEnabled();
  const entries = useSidebarEntries();
  const { links } = useWorkbenchNavLinks();
  const home = links.find(link => link.section === 'home');
  const { allowed } = useProcurementCenterAccess(isDesktopEmbedded() && home?.to?.startsWith('/menu-unavailable') === false);
  const { shown } = splitSidebarEntries(entries);
  const navEntries = entries.map(({ id, to, label, active }) => ({
    id: String(id), path: to, label, active, primary: shown.some(entry => entry.id === id),
  }));
  if (allowed) navEntries.push({
    id: 'zhgyl-procurement',
    path: PROCUREMENT_PATH,
    label: localize('zhgyl.procurementCenter'),
    active: sidebarChatEntry(pathname, search)?.startsWith('zhgyl-') ?? false,
    primary: true,
  });
  const payload = JSON.stringify({
    settings: { aiAccess },
    entries: navEntries,
    branding: workbenchBranding(bsConfig, localize('dshChat.welcome')),
    homeLabel: home?.label,
    path: pathname + search,
  });
  useEffect(() => {
    if (isDesktopEmbedded()) window.dshChatPresentation?.reportNavigation?.(JSON.parse(payload));
  }, [payload]);
  return null;
}
