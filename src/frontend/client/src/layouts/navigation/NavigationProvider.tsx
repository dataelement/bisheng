import { checkMenuAccessPendingApi } from '~/api/approval';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { isApiError } from '@bisheng/api-client';
import { Button, Modal } from '@bisheng/ui';
import { useEffect, useState, type ReactNode } from 'react';
import { getNavigation } from '~/api/navigation';
import { useAuthContext, useLocalize } from '~/hooks';
import { useClientEnvironment } from '~/hooks/useClientEnvironment';
import { readDesktopPresentation } from '~/utils/clientEnvironment';
import { LoadingIcon } from '~/components/ui/icon/Loading';
import { NavigationContext } from './context';
import { lastSectionPaths } from '../appModuleNavPaths';
import { applyLayout, parseLayout, type Move } from './layout';
import { CustomizeSidebar } from './CustomizeSidebar';

interface Props { children: ReactNode }

export function NavigationProvider({ children }: Props) {
  const { user } = useAuthContext();
  const { channel } = useClientEnvironment();
  if (!user?.id || !user.tenant_id) return <>{children}</>;
  const scope = ['sidebar', user.tenant_id, user.id, channel].join(':');
  return <ScopedNavigation key={scope} scope={scope} tenant={user.tenant_id} userId={String(user.id)}
    desktop={channel === 'desktop'}>{children}</ScopedNavigation>;
}

interface ScopedProps extends Props { scope: string; tenant: number; userId: string; desktop: boolean }

function ScopedNavigation({ scope, tenant, userId, desktop, children }: ScopedProps) {
  const t = useLocalize();
  const [open, setOpen] = useState(false);
  const [changes, setChanges] = useState<Move[]>();
  const [readFailed, setReadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const result = useQuery({
    queryKey: ['enterprise-navigation', scope],
    queryFn: ({ signal }) => getNavigation(tenant, userId, signal),
    cacheTime: 0, retry: false, refetchInterval: 30000, refetchIntervalInBackground: desktop,
    refetchOnWindowFocus: 'always', refetchOnReconnect: 'always',
  });
  const client = useQueryClient();
  const applicants = result.data?.menu_approval_mode_workbench && !result.isError
    ? result.data.entries.filter(e => e.kind === 'builtin' && e.access === 'apply').map(e => e.id) : [];
  if (result.data?.menu_approval_mode_workbench && !result.isError && !result.data.web_menu.includes('home')) applicants.push('home');
  const pendingKey = (id: string) => ['menu-pending', scope, id];
  const checks = useQueries({ queries: applicants.map(id => ({
    queryKey: pendingKey(id), queryFn: async () => (await checkMenuAccessPendingApi(id)).has_pending,
    retry: false, cacheTime: 0, refetchInterval: 30000, refetchIntervalInBackground: desktop,
  })) });
  const pending = new Set(applicants.filter((_, i) => checks[i].data));
  const markPending = (plugin: string) => client.setQueryData(pendingKey(plugin), true);
  useEffect(() => {
    // These module-level return paths belong to a single account.
    for (const section of Object.keys(lastSectionPaths)) delete lastSectionPaths[section];
  }, [scope]);
  useEffect(() => {
    let live = true;
    async function read() {
      try {
        const bridge = desktop && readDesktopPresentation();
        const value = bridge && bridge.readSidebarLayout ? await bridge.readSidebarLayout(scope) : localStorage.getItem(scope);
        if (live) setChanges(parseLayout(value));
      } catch {
        if (live) { setChanges([]); setReadFailed(true); }
      }
    }
    void read();
    return () => { live = false; };
  }, [scope, desktop, attempt]);

  const { refetch } = result;
  useEffect(() => {
    if (!desktop) return;
    const retryNavigation = (event: Event) => {
      // Acknowledge the shell request before starting I/O so it won't reload the workspace.
      event.preventDefault();
      void refetch({ cancelRefetch: false });
    };
    const customize = () => setOpen(true);
    window.addEventListener('dsh:customize-sidebar', customize);
    window.addEventListener('dsh:retry-sidebar', retryNavigation);
    return () => {
      window.removeEventListener('dsh:customize-sidebar', customize);
      window.removeEventListener('dsh:retry-sidebar', retryNavigation);
    };
  }, [desktop, refetch]);

  const state = result.isError ? 'error' : result.isLoading || !changes ? 'loading' : 'ready';
  useEffect(() => {
    if (desktop && state !== 'ready') {
      readDesktopPresentation().reportNavigation?.({
        entries: [], path: '/', navigationV2: {
          version: 2, tenantId: String(tenant), userId, revision: '', state, homeAccess: 'hidden', entries: [],
        },
      });
    }
  }, [desktop, state, tenant, userId]);
  async function save(next: Move[]) {
    const value = next.length ? JSON.stringify(next) : null;
    const bridge = desktop && readDesktopPresentation();
    if (bridge && bridge.writeSidebarLayout) await bridge.writeSidebarLayout(scope, value);
    else if (value) localStorage.setItem(scope, value);
    else localStorage.removeItem(scope);
    setChanges(next);
  }
  const retryLayout = () => { setReadFailed(false); setAttempt(n => n + 1); };
  // Preserve the workbench (including unsent drafts) only for a transient
  // background failure. Never reuse a rejected or mismatched identity.
  const error = result.error;
  const suspended = result.isError && result.data != null && isApiError(error) &&
    (error.kind === 'network' || error.kind === 'timeout' || (error.httpStatus ?? 0) >= 500 || error.status_code === 24006);
  const retry = <Button loading={result.isFetching} onClick={() => void result.refetch()}>{t('com_ui_retry')}</Button>;
  if (result.isError && !suspended) {
    const reason = isApiError(result.error) && result.error.kind === 'business' ? result.error.message : null;
    return <div className="m-auto flex h-screen flex-col items-center justify-center gap-3" role="alert">
      {reason || t('com_workbench_sidebar.failed')}
      {retry}
    </div>;
  }
  if (!changes || result.isLoading) return <LoadingIcon className="m-auto size-8" />;
  if (!result.data) return <>{children}</>;
  const layout = { ...result.data, entries: applyLayout(result.data.entries, changes) };
  return (
    <NavigationContext.Provider value={{ layout, changes, save, suspended, readFailed, pending, markPending, retryLayout }}>
      <div className={suspended ? 'hidden' : 'contents'} hidden={suspended}>
        {children}
      </div>
      {suspended && <Modal open closable={false} size="small" title={t('com_workbench_sidebar.failed')}
        footer={retry}><div role="alert">{t('com_workbench_sidebar.paused')}</div></Modal>}
      {!suspended && open && <CustomizeSidebar onClose={() => setOpen(false)} readFailed={readFailed}
        onRetry={retryLayout} />}
    </NavigationContext.Provider>
  );
}
