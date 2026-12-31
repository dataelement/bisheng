import { canApply, useNavigationState } from '~/layouts/navigation/context';
import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { isApiError } from '@bisheng/api-client';
import { applyMenuAccessApi, checkMenuAccessPendingApi } from '~/api/approval';
import { useToastContext } from '~/Providers';
import { NotificationSeverity } from '~/common';
import { useAuthContext, useLocalize, useWorkbenchMenuNames, type WorkbenchMenuKey } from '~/hooks';
import { WorkbenchEmptyIllustration } from '~/components/workbench/WorkbenchEmptyIllustration';
import { Button } from '~/components/ui/Button';
import { CommentDialog } from '~/components/ui/CommentDialog';

/** Plugin id → workbench menu key, so the copy uses the admin-configured entry name. */
const MENU_NAME_KEYS: Record<string, WorkbenchMenuKey> = {
  home: 'home',
  knowledge_space: 'knowledge',
  subscription: 'channel',
  apps: 'apps',
};

const PLUGIN_DEFAULT_ROUTES: Record<string, string> = {
  home: '/c/new',
  square: '/square',
  capabilities: '/capabilities',
  knowledge_space: '/knowledge',
  subscription: '/channel',
  apps: '/apps',
};

export default function MenuUnavailablePage() {
  const [searchParams] = useSearchParams();
  const { user } = useAuthContext();
  const navigate = useNavigate();
  const localize = useLocalize();
  const menuNames = useWorkbenchMenuNames();
  const { showToast } = useToastContext();

  const pluginId = searchParams.get('plugin') || '';
  const { layout, pending, markPending } = useNavigationState() ?? {};
  const hasPlugin = layout ? layout.web_menu.includes(pluginId) : Array.isArray((user as { plugins?: string[] } | null)?.plugins)
    && Boolean((user as { plugins?: string[] } | null)?.plugins?.includes(pluginId));
  // Workspace menu-unavailable flow uses the workbench approval scope (legacy flag as fallback).
  const menuApprovalMode = Boolean(
    (user as { menu_approval_mode_workbench?: boolean; menu_approval_mode?: boolean } | null)
      ?.menu_approval_mode_workbench
    ?? (user as { menu_approval_mode?: boolean } | null)?.menu_approval_mode,
  );
  const mayApply = layout ? canApply(layout, pluginId) : Boolean(pluginId) && menuApprovalMode && !hasPlugin;

  // If the user already has the permission (e.g. approval was granted and they refreshed),
  // redirect to the target page automatically.
  useEffect(() => {
    if (!hasPlugin || !pluginId) return;
    const target = PLUGIN_DEFAULT_ROUTES[pluginId] ?? '/';
    navigate(target, { replace: true });
  }, [hasPlugin, pluginId]);
  const menuNameKey = MENU_NAME_KEYS[pluginId];
  const menuName = layout?.entries.find(item => item.kind === 'builtin' && item.id === pluginId)?.label ||
    (pluginId === 'square' ? localize('com_workbench_sidebar.square') :
      pluginId === 'capabilities' ? localize('com_capability_center.title') : pluginId ? (menuNameKey ? menuNames[menuNameKey] : pluginId) : '');

  const [showDialog, setShowDialog] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [legacyApplied, setApplied] = useState(false);
  const applied = pending?.has(pluginId) ?? legacyApplied;

  // When the target plugin changes: immediately clear stale "已申请" state, then
  // verify whether there is already a pending application for the new plugin.
  // Cleanup cancels any in-flight request so a slow response for a previous
  // plugin cannot overwrite the result for the current one.
  useEffect(() => {
    setApplied(false);
    if (pending || !mayApply || !pluginId) return;
    let cancelled = false;
    const refresh = () => checkMenuAccessPendingApi(pluginId)
      .then((res) => { if (!cancelled) setApplied(res.has_pending); })
      .catch(() => { /* ignore — fall back to unapplied state */ });
    void refresh();
    const timer = window.setInterval(refresh, 30000);
    window.addEventListener('focus', refresh);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
    };
  }, [mayApply, pluginId, pending]);

  const handleSubmit = async (reason: string) => {
    if (!mayApply || !pluginId || submitting) return;
    setSubmitting(true);
    try {
      await applyMenuAccessApi({
        menu_key: pluginId,
        menu_name: menuName || pluginId,
        reason: reason || undefined,
      });
      markPending?.(pluginId);
      setApplied(true);
      setShowDialog(false);
      showToast({
        message: localize('com_menu_unavailable_apply_success'),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch (err) {
      if (isApiError(err) && (err.kind === 'canceled' || err.presentation !== 'none')) return;
      showToast({
        message: err instanceof Error ? err.message : localize('com_menu_unavailable_apply_failed'),
        severity: NotificationSeverity.WARNING,
      });
      if (isApiError(err)) err.presentation = 'toast';
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-[320px] w-full flex-1 flex-col items-center justify-center gap-4 bg-white px-8 text-center">
      <WorkbenchEmptyIllustration />
      <div className="flex flex-col items-center gap-1">
        <p className="text-base font-medium leading-6 text-text-1" role="status">
          {localize('com_menu_unavailable_no_permission')}
        </p>
        {mayApply && (
          <p className="text-sm leading-[22px] text-text-3">
            {localize('com_menu_unavailable_apply_hint', { menu: menuName || pluginId } as any)}
          </p>
        )}
      </div>
      {mayApply && (
        <Button
          className="h-8 rounded-md px-4"
          disabled={applied}
          onClick={() => setShowDialog(true)}
        >
          {applied
            ? localize('com_menu_unavailable_apply_submitted')
            : localize('com_menu_unavailable_apply_button')}
        </Button>
      )}

      {/* Apply reason dialog — shared shell with the message-feedback dialog. */}
      <CommentDialog
        open={showDialog}
        onOpenChange={(open) => { if (!submitting) setShowDialog(open); }}
        title={localize('com_menu_unavailable_apply_button')}
        placeholder={localize('com_menu_unavailable_reason_placeholder') as string}
        submitting={submitting}
        submittingText={localize('com_menu_unavailable_apply_submitting')}
        onSubmit={(reason) => void handleSubmit(reason)}
      />
    </div>
  );
}
