import { useClientEnvironment } from '~/hooks/useClientEnvironment';
import { useHostedSession } from './useHostedSession';
import type { Entry } from './layout';
import { NavigationIcon } from './NavigationIcon';
import { ArrowLeft, ExternalLink, RefreshCcw, X } from 'lucide-react';
import { Navigate, useNavigate, useParams } from 'react-router-dom';
import { useLocalize } from '~/hooks';
import { useNavigationState } from './context';

export function HostedWorkspace() {
  const { id } = useParams();
  const { channel } = useClientEnvironment();
  const { layout, suspended } = useNavigationState() ?? {};
  const app = layout?.entries.find(entry => entry.id === id && entry.kind === 'hosted' && entry.access === 'granted');
  if (!app?.slug || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(app.slug)) {
    return <Navigate to="/menu-unavailable" replace />;
  }
  return <HostedApplication key={[channel, id, app.slug].join('/')} app={app} suspended={suspended} slug={app.slug} web={channel === 'web'} />;
}

function HostedApplication({ app, slug, web, suspended }: { app: Entry; slug: string; web: boolean; suspended?: boolean }) {
  const t = useLocalize();
  const navigate = useNavigate();
  const { frame, origin, notice, generation, refresh, dismiss } = useHostedSession(slug, web, suspended);
  const path = '/apps/' + encodeURIComponent(slug) + '/';
  return (
    <section className="flex h-full min-h-0 w-full flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b border-border-base px-4">
        <button className="rounded-md p-1.5 hover:bg-fill-2" aria-label={t('com_workbench_sidebar.back')} title={t('com_workbench_sidebar.back')} onClick={() => navigate('/')}>
          <ArrowLeft className="size-4" />
        </button>
        <NavigationIcon entry={app} />
        <h1 className="truncate text-body font-medium">{app.label}</h1>
        <span className="hidden shrink-0 text-xs text-text-2 sm:inline">{t('com_app.type_hosted_app')}</span>
        <button className="ml-auto rounded-md p-1.5 hover:bg-fill-2" aria-label={t('com_workbench_sidebar.refreshApp')} title={t('com_workbench_sidebar.refreshApp')} onClick={refresh}>
          <RefreshCcw className="size-4" />
        </button>
        <a href={path} target="_blank" rel="noopener noreferrer"
          className="flex shrink-0 items-center gap-1.5 rounded-md border border-border-base px-2.5 py-1 text-body-sm text-text-1 hover:bg-fill-1">
          <ExternalLink className="size-4" />{t('com_linsight_opens_in_new_tab')}
        </a>
      </header>
      {/* Hosted code must not acquire the workspace origin or navigate its parent. */}
      {notice && <div role="status" className="flex items-center gap-3 border-b border-border-base px-4 py-2 text-body-sm">
        {notice === 'gateway' ? t('com_workbench_sidebar.failed') : notice === 'failed' ? t('platformAuth.serviceUnavailable') : notice === 'blocked'
          ? t('com_workbench_sidebar.hostedBlocked') : t('com_workbench_sidebar.hostedRetry')}
        {(notice === 'failed' || notice === 'gateway') && <button className="underline" onClick={refresh}>{t('platformAuth.retry')}</button>}
        {notice === 'interrupted' && <button className="ml-auto" aria-label={t('com_ui_close_notification')} onClick={dismiss}>
          <X className="size-4" />
        </button>}
      </div>}
      {origin !== null && <iframe ref={frame} key={app.id + '/' + generation} className="min-h-0 w-full flex-1 border-0" title={app.label || t('com_workbench_sidebar.openApp')}
        referrerPolicy="no-referrer" sandbox={origin ? 'allow-scripts allow-forms allow-same-origin' : 'allow-scripts allow-forms'}
        src={origin + path} />}
    </section>
  );
}
