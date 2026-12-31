import { moveVisible, type Group } from './navigation/layout';
import { navigationIcon } from './navigation/NavigationIcon';
import { useNavigationState } from './navigation/context';
import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import { useLocalize } from "~/hooks";
import { QueryKeys } from "~/types/chat";
import { workbenchBranding } from "~/components/Chat/workbenchBranding";
import { useLocation } from "react-router-dom";
import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { readDesktopPresentation } from "~/utils/clientEnvironment";
import { resendConversationActivity } from "~/components/Chat/desktopConversationBridge";
import { useDesktopNavigation } from "~/components/Chat/useDesktopNavigation";
import { useDesktopAppearance } from "~/components/Chat/useDesktopAppearance";
import { useWorkbenchNavLinks } from "./useWorkbenchNavLinks";
import {
  splitSidebarEntries,
  useSidebarEntries,
} from "./WorkbenchSidebar/useSidebarEntries";
import { usePersonalTokenEnabled } from "~/hooks/useVersionManagementEnabled";
import { useDesktopLocale } from "./useDesktopLocale";
import { useDesktopProjectRefresh } from "~/hooks/useChatProjects";
import { useProjectMigration } from "~/hooks/useProjectMigration";

/** The web app owns grants, labels and ordering; the host owns desktop navigation chrome. */
export function DesktopShellBridge() {
  useDesktopProjectRefresh();
  useProjectMigration();
  useDesktopNavigation();
  useDesktopAppearance();
  useDesktopLocale();
  const {
    channel,
    capabilities: { hasNativePresentation },
  } = useClientEnvironment();
  const queryClient = useQueryClient();
  const { pathname, search } = useLocation();
  const { data: bsConfig } = useGetBsConfig();
  const localize = useLocalize();
  const aiAccess = usePersonalTokenEnabled();
  const entries = useSidebarEntries();
  const { links } = useWorkbenchNavLinks();
  const { shown } = splitSidebarEntries(
    entries,
    links.some((link) => link.section === "home"),
  );
  const navigation = useNavigationState();
  const { layout, suspended, pending, readFailed } = navigation ?? {};
  const inlineEditor = channel === 'desktop' && !readFailed && !suspended;
  useEffect(() => {
    if (!inlineEditor || !navigation || !layout) return;
    const edit = (event: Event) => {
      const detail = (event as CustomEvent<{
        tenantId: string; userId: string; revision: string; edit: { action: 'reset' } |
          { action: 'move'; key: string; group: Group; index: number }; result?: Promise<boolean>;
      }>).detail;
      if (!detail || detail.tenantId !== String(layout.tenant_id) || detail.userId !== String(layout.user_id)
        || detail.revision !== layout.revision) return;
      const command = detail.edit;
      if (!command || (command.action !== 'move' && command.action !== 'reset')) return;
      let changes: typeof navigation.changes = [];
      if (command.action === 'move') {
        const { key, group, index } = command;
        const visible = entries.flatMap(row => row.source ? [row.source] : []);
        const next = moveVisible(layout.entries, visible, navigation.changes, key, group, index);
        if (!next) return;
        changes = next;
      }
      detail.result = navigation.save(changes).then(() => true, () => false);
    };
    window.addEventListener('dsh:edit-sidebar', edit);
    return () => window.removeEventListener('dsh:edit-sidebar', edit);
  }, [inlineEditor, navigation, layout, entries]);
  const payload = JSON.stringify({
    navigationV2: layout && {
      version: 2, tenantId: String(layout.tenant_id), userId: String(layout.user_id), revision: layout.revision,
      state: 'ready', inlineEditor: inlineEditor ? 'groups' : false,
      homeAccess: layout.web_menu.includes('home') ? 'granted' : layout.menu_approval_mode_workbench ? 'apply' : 'hidden',
      ...(!layout.web_menu.includes('home') && layout.menu_approval_mode_workbench && { homePending: !!pending?.has('home') }),
      entries: entries.flatMap(({ source, label, active }) => source ? [{
        ...(source.access === 'apply' && { pending: !!pending?.has(source.id) }),
        id: source.id, kind: source.kind, group: source.group, icon: navigationIcon(source.icon) ? source.icon : '', access: source.access, label, active,
      }] : []),
    },
    settings: { aiAccess },
    entries: entries.filter(({ source }) => !source || (source.kind === 'builtin' &&
      !(source.access === 'apply' && ['capabilities', 'square'].includes(source.id)))).map(({ id, to, label, active }) => ({
      id,
      path: to,
      label,
      active,
      primary: shown.some((entry) => entry.id === id),
    })),
    branding: workbenchBranding(bsConfig, localize("dshChat.welcome")),
    homeLabel: links.find((link) => link.section === "home")?.label,
    path: pathname + search,
  });
  useEffect(() => {
    if (channel === "desktop" && !suspended)
      readDesktopPresentation().reportNavigation?.(JSON.parse(payload));
  }, [payload, channel, hasNativePresentation, suspended]);
  useEffect(() => {
    if (channel !== "desktop" || !hasNativePresentation) return;
    return readDesktopPresentation().onProfileChanged?.(() => {
      void queryClient.invalidateQueries({ queryKey: ['enterprise-navigation'] });
      void queryClient.invalidateQueries({ queryKey: [QueryKeys.user], exact: true });
    });
  }, [channel, hasNativePresentation, queryClient]);
  // The host drops activity reported under a stale path, e.g. while /c/new becomes /c/<id>.
  useEffect(() => {
    resendConversationActivity();
  }, [pathname]);
  return null;
}
