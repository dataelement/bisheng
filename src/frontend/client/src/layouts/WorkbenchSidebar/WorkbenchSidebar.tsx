import { CustomizeSidebar } from '../navigation/CustomizeSidebar';
import { AccessBadge } from '../navigation/AccessBadge';
import { ExternalLink, SlidersHorizontal } from 'lucide-react';
import { useNavigationState } from '../navigation/context';
import { openExternalApp } from '~/pages/apps/appUtils';
import { Dropdown, DropdownItem, DropdownSeparator } from "@bisheng/ui";
import { Tooltip } from '@bisheng/ui';
import { Outlined } from 'bisheng-icons';
import type { MouseEvent, MutableRefObject, ReactElement, ReactNode } from 'react';
import { cloneElement, useEffect, useRef, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { SidebarCredits } from '~/components/dsh/SidebarCredits';
import { useStartNewChat } from '~/components/Nav/NewChat';
import { useAuthContext, useLocalize } from '~/hooks';
import { useConversationsInfiniteQuery, useGetBsConfig } from '~/hooks/queries/data-provider';
import { cn } from '~/utils';
import { getPlatformAdminPanelUrl } from '~/utils/platformAdminUrl';
import { UserPopMenu } from '../UserPopMenu';
import { useWorkbenchNavLinks } from '../useWorkbenchNavLinks';
import { SidebarConversationList } from './SidebarConversationList';
import { SidebarProjects } from './SidebarProjects';
import type { SidebarEntry } from './useSidebarEntries';
import { splitSidebarEntries, useSidebarEntries } from './useSidebarEntries';
import { WorkbenchSidebarUnderlay } from './WorkbenchSidebarUnderlay';
import './workbench-navigation.css';

const BRAND_LINK = 'flex h-8 min-w-0 items-center gap-2.5';

const NAV_ROW = 'flex w-full items-center min-h-[35px] gap-2.5 rounded-lg px-2.5 py-1 text-left text-body text-text-1 transition-colors hover:bg-fill-1';
const noop = () => undefined;

/** Stable hooks for UI smoke scripts; independent of labels and order. */
const ENTRY_TEST_IDS: Record<SidebarEntry['id'], string> = {
  knowledge: 'sidebar-nav-knowledge',
  channel: 'sidebar-nav-channel',
  apps: 'sidebar-nav-apps',
  skills: 'sidebar-nav-skills',
  capabilities: 'sidebar-nav-capabilities',
  square: 'sidebar-nav-square',
};

interface SidebarNavRowProps {
  to: string;
  icon: ReactNode;
  label: string;
  suffix?: ReactNode;
  active?: boolean;
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void;
  testId?: string;
}

function SidebarNavRow({ to, icon, label, suffix, active = false, onClick, testId }: SidebarNavRowProps) {
  return (
    <NavLink to={to} onClick={onClick} data-testid={testId} title={label} className={cn(NAV_ROW, active && 'bg-blue-50 text-blue-500 hover:bg-blue-50', testId === 'sidebar-new-chat' && 'mb-1 justify-center border border-border-base bg-white shadow-sm')}>
      {cloneElement(icon as ReactElement, { className: 'size-[18px] shrink-0' })}
      <span className="min-w-0 truncate py-px">{label}</span>
      {suffix}
    </NavLink>
  );
}

/**
 * Workbench sidebar (Figma 13139:111432): brand row, module entries, projects,
 * the conversation list and the account row, present on every workbench page.
 * Narrow screens reveal the same content underneath the translated page.
 *
 * The module area lists the modules the account may open — what the user HAS — then 广场,
 * what they can discover across all of them. Published groups replace the legacy four-row split.
 */
interface WorkbenchSidebarProps {
  /** Keep it mounted but out of layout (设置 swaps its own nav into this slot), so the
   *  conversation list keeps its loaded pages and the 项目 folders their open state. */
  hidden?: boolean;
  mobile?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  triggerRef?: MutableRefObject<HTMLElement | null>;
}

export function WorkbenchSidebar({ hidden = false, mobile = false, open = false, onOpenChange = noop, triggerRef: externalTriggerRef }: WorkbenchSidebarProps) {
  const localize = useLocalize();
  const { isAuthenticated } = useAuthContext();
  const { pathname } = useLocation();
  const { data: bsConfig } = useGetBsConfig();
  const navigate = useNavigate();
  const { links, showAdminEntry } = useWorkbenchNavLinks();
  const navigation = useNavigationState();
  const navRef = useRef<HTMLElement>(null);
  const [editing, setEditing] = useState(false);
  useEffect(() => {
    if (hidden || (mobile && !open) || navigation?.suspended) setEditing(false);
  }, [hidden, mobile, open, navigation?.suspended]);
  const allEntries = useSidebarEntries();
  const suffix = ({ source }: SidebarEntry) => source?.access === 'apply'
    ? <AccessBadge plugin={source.id} />
    : source?.kind === 'external' ? <ExternalLink className="size-3.5 shrink-0 text-text-2" /> : null;
  const startNewChat = useStartNewChat();
  const [openProjectIds, setOpenProjectIds] = useState<string[]>([]);
  const scrollPosition = useRef(0);
  const fallbackTriggerRef = useRef<HTMLElement | null>(null);
  const triggerRef = externalTriggerRef ?? fallbackTriggerRef;

  const homeLink = links.find((link) => link.section === 'home');
  const { shown: entries, more } = splitSidebarEntries(allEntries, homeLink !== undefined);
  // Web-only. Keep the library in overflow even when fewer modules are granted.
  const moreEntries: SidebarEntry[] = [
    { id: 'library', to: '/library', icon: <Outlined.Books />, label: localize('com_library.title'), active: pathname === '/library' },
    ...more,
  ];
  const moreActive = moreEntries.some((entry) => entry.active);
  const brandName = bsConfig?.homeMenuDisplayName?.trim() || localize('bisheng'); // blank = white-label brand name
  const logoSrc = bsConfig?.sidebarIcon?.image ? __APP_ENV__.BASE_URL + bsConfig.sidebarIcon.image : '';

  // A granted 首页 starts a fresh chat; without the grant the link target is the
  // menu-unavailable placeholder and must navigate normally.
  const homeGranted = homeLink?.to.startsWith('/menu-unavailable') === false;
  // Keep the query subscribed even while the narrow-screen content is unmounted.
  const conversationsQuery = useConversationsInfiniteQuery(
    { pageNumber: '1', isArchived: false },
    { enabled: isAuthenticated && homeGranted },
  );
  const handleNavigate = () => {
    if (!mobile) return;
    // Navigation owns the next page's focus; do not restore an obsolete trigger.
    triggerRef.current = null;
    onOpenChange(false);
  };
  const handleNewChat = (event: MouseEvent<HTMLAnchorElement>) => {
    if (!homeGranted || event.button !== 0 || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    startNewChat();
    handleNavigate();
  };

  // Re-navigating to the path we are already on still mints a fresh location.key
  // and re-runs every effect keyed on it, for nothing the user can see.
  const handleSamePathClick = (to: string) => (event: MouseEvent<HTMLAnchorElement>) => {
    if (to === pathname) event.preventDefault();
    handleNavigate();
  };

  const openExternal = (entry: SidebarEntry) => {
    if (entry.source?.kind !== 'external') return false;
    openExternalApp(entry.source.id, false, navigate);
    return true;
  };
  const brand = (
    <>
      {logoSrc ? <img src={logoSrc} className="workbench-sidebar-logo size-6 shrink-0 object-contain" alt="" /> : null}
      <span className="workbench-sidebar-brand truncate text-h4 font-semibold text-text-1">{brandName}</span>
    </>
  );

  const sidebar = (
    <aside
      data-workbench-sidebar
      className={cn(
        'relative h-[100dvh] w-[240px] shrink-0 flex-col gap-3 overflow-hidden border-r-[0.5px] border-border-base bg-white px-3 pb-3',
        hidden ? 'hidden' : 'flex',
        mobile ? 'workbench-sidebar-mobile border-0' : 'pt-5',
      )}
    >
      <div className="flex h-8 w-full shrink-0 items-center justify-between gap-1 px-2">
        {homeLink ? (
          <NavLink
            to={homeLink.to}
            onClick={handleSamePathClick(homeLink.to)}
            aria-label={localize('com_workbench_sidebar.home')}
            className={BRAND_LINK}
          >
            {brand}
          </NavLink>
        ) : (
          <div className={BRAND_LINK}>{brand}</div>
        )}
      </div>

      <nav ref={navRef} className="flex max-h-[60vh] w-full shrink-0 flex-col gap-1 overflow-y-auto pb-4">
        {homeLink && (
          <SidebarNavRow
            to={homeGranted ? '/c/new' : homeLink.to}
            icon={<Outlined.MessagePlus />}
            label={localize('com_nav_start_new_chat')}
            suffix={!homeGranted && <AccessBadge plugin="home" />}
            onClick={handleNewChat}
            testId="sidebar-new-chat"
          />
        )}
        {entries.map((entry) => (
          <SidebarNavRow
            key={entry.id}
            to={entry.to}
            icon={entry.icon}
            label={entry.label}
            suffix={suffix(entry)}
            active={entry.active}
            onClick={event => {
              if (openExternal(entry)) { event.preventDefault(); handleNavigate(); }
              else handleSamePathClick(entry.to)(event);
            }}
            testId={ENTRY_TEST_IDS[entry.id]}
          />
        ))}
        {moreEntries.length > 0 && (
          <Dropdown
            align="start"
            onCloseAutoFocus={event => {
              if (editing) event.preventDefault();
            }}
            panelClassName="w-[var(--radix-dropdown-menu-trigger-width)] min-w-0 max-w-none"
            menu={<>
              {navigation && <div className="px-2 py-1 text-xs text-text-2">{localize('com_workbench_sidebar.moreTitle')}</div>}
              {moreEntries.map((entry) => (
                <DropdownItem
                  key={entry.id}
                  icon={entry.icon}
                  data-testid={ENTRY_TEST_IDS[entry.id]}
                  onSelect={() => {
                    if (!openExternal(entry) && entry.to !== pathname) navigate(entry.to);
                    handleNavigate();
                  }}
                ><span className="flex min-w-0 items-center gap-2"><span className="truncate" title={entry.label}>{entry.label}</span>{suffix(entry)}</span></DropdownItem>
              ))}
              {navigation && <><DropdownSeparator /><DropdownItem icon={<SlidersHorizontal className="size-4" />} onSelect={() => setEditing(true)}>
                {localize('com_workbench_sidebar.customize')}
              </DropdownItem></>}
             </>}>
              <button
                type="button"
                data-testid="sidebar-nav-more"
                className={cn(NAV_ROW, 'data-[state=open]:bg-fill-1', moreActive && 'bg-fill-2 hover:bg-fill-2')}
              >
                <Outlined.More className="size-4 shrink-0" />
                <span className="min-w-0 flex-1 truncate py-px">{localize('com_workbench_sidebar.more')}</span>
              </button>
             </Dropdown>
        )}
      </nav>
      {editing && navigation && !navigation.suspended && (
        <CustomizeSidebar key={navigation.layout.revision} anchor={navRef}
          onClose={() => setEditing(false)} readFailed={!!navigation.readFailed}
          onRetry={navigation.retryLayout ?? noop} />
      )}

      {homeLink && homeGranted ? (
        <SidebarConversationList
          query={conversationsQuery}
          scrollPosition={scrollPosition}
          onNavigate={handleNavigate}
          leading={<SidebarProjects openIds={openProjectIds}
            onOpenIdsChange={setOpenProjectIds} onNavigate={handleNavigate} onStartChat={startNewChat} />}
        />
      ) : (
        <div className="min-h-0 flex-1" />
      )}

      <div className="h-px w-full shrink-0 bg-border-base" />
      <SidebarCredits onNavigate={handleNavigate} />
      {/* Two controls, one row chrome: both 32px tall with the nav rows' 8px radius and
          fill-1 hover — the account button stretches, the admin link is the 32px square. */}
      <div className="flex w-full shrink-0 items-center justify-between gap-1">
        <UserPopMenu variant="sidebar" onNavigate={handleNavigate} />
        {showAdminEntry && (
          <Tooltip content={localize('com_nav_admin_panel')}>
            <a
              href={getPlatformAdminPanelUrl()}
              target="_blank"
              rel="noreferrer"
              aria-label={localize('com_nav_admin_panel')}
              data-testid="sidebar-admin-entry"
              onClick={handleNavigate}
              className="flex size-8 shrink-0 items-center justify-center rounded-lg text-text-1 outline-none transition-colors hover:bg-fill-1 focus-visible:bg-fill-1"
            >
              <Outlined.DeviceDesktopExchange className="size-4" />
            </a>
          </Tooltip>
        )}
      </div>
    </aside>
  );

  return mobile ? (
    <WorkbenchSidebarUnderlay open={open} onOpenChange={onOpenChange} triggerRef={triggerRef}
      label={brandName} closeLabel={localize('com_nav_close_sidebar')}>
      {sidebar}
    </WorkbenchSidebarUnderlay>
  ) : sidebar;
}
