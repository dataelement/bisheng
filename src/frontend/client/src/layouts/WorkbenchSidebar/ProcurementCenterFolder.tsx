import { Outlined } from 'bisheng-icons';
import { ChevronDown } from 'lucide-react';
import { useId, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { AdvisorNavIcon } from '~/components/zhgyl/AdvisorIcons';
import { useProcurementCenterAccess } from '~/components/zhgyl/ProcurementCenterGate';
import { PROCUREMENT_PATH } from '~/components/zhgyl/procurementPath';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';
import { SidebarNavRow, SIDEBAR_NAV_ROW_ACTIVE_CLASS_NAME, SIDEBAR_NAV_ROW_CLASS_NAME } from './SidebarNavRow';
import { sidebarChatEntry } from './sidebarChatEntry';

export function ProcurementCenterFolder({ canOpenChatModules }: { canOpenChatModules: boolean }) {
  const t = useLocalize();
  const { key, pathname, search } = useLocation();
  const { allowed } = useProcurementCenterAccess();
  const selected = sidebarChatEntry(pathname, search);
  const active = selected?.startsWith('zhgyl-') ?? false;
  const [folder, setFolder] = useState({ key, open: active });
  if (folder.key !== key) setFolder({ key, open: active });
  const open = folder.key === key ? folder.open : active;
  const contentId = useId();

  if (!allowed || !canOpenChatModules) return null;

  return (
    <div className="min-w-0 pt-1">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={contentId}
        className={cn(
          SIDEBAR_NAV_ROW_CLASS_NAME,
          'hover:bg-[#dfeaf5]',
          active && (open ? 'font-semibold text-[#1f5d95]' : SIDEBAR_NAV_ROW_ACTIVE_CLASS_NAME),
        )}
        onClick={() => setFolder({ key, open: !open })}
      >
        {open
          ? <Outlined.FolderOpen className="size-4 shrink-0" />
          : <Outlined.FolderClose className="size-4 shrink-0" />}
        <span className="min-w-0 flex-1 truncate">{t('zhgyl.procurementCenter')}</span>
        <ChevronDown aria-hidden="true" className={cn('size-3.5 shrink-0 transition-transform motion-reduce:transition-none', !active && 'text-text-3', !open && '-rotate-90')} />
      </button>
      <div id={contentId} hidden={!open} className="ml-4 mt-1 space-y-0.5 border-l border-border-base pl-2">
        <SidebarNavRow
          to={PROCUREMENT_PATH}
          entryId="zhgyl-procurement"
          icon={<Outlined.Newspaper />}
          label={t('zhgyl.navigation')}
          active={selected === 'zhgyl-procurement'}
        />
        <SidebarNavRow
          to="/c/new?module=procurement-forecast"
          entryId="zhgyl-forecast"
          icon={<AdvisorNavIcon module="forecast" />}
          label={t('zhgyl.forecast')}
          active={selected === 'zhgyl-forecast'}
        />
        <SidebarNavRow
          to="/c/new?module=order-tracking"
          entryId="zhgyl-orders"
          icon={<AdvisorNavIcon module="orders" />}
          label={t('zhgyl.orders')}
          active={selected === 'zhgyl-orders'}
        />
      </div>
    </div>
  );
}
