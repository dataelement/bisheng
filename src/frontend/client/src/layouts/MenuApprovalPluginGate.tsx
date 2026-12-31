import { canApply, useNavigationState } from './navigation/context';
import type { ReactNode } from 'react';
import { Navigate } from 'react-router-dom';
import { useAuthContext } from '~/hooks';

type MenuApprovalUser = {
  plugins?: unknown;
  menu_approval_mode?: boolean;
  menu_approval_mode_workbench?: boolean;
};

/**
 * With menu approval enabled, workbench sections without the corresponding WEB_MENU plugin
 * show the blank placeholder (/menu-unavailable), same as Sidebar NavLink targets.
 */
export default function MenuApprovalPluginGate({
  pluginId,
  children,
}: {
  pluginId: string;
  children: ReactNode;
}) {
  const { user } = useAuthContext();
  const layout = useNavigationState()?.layout;
  if (layout) {
    if (layout.web_menu.includes(pluginId)) return <>{children}</>;
    const target = canApply(layout, pluginId) ? '/menu-unavailable?plugin=' + encodeURIComponent(pluginId) : '/menu-unavailable';
    return <Navigate to={target} replace />;
  }
  // On legacy servers skills followed home, and the square filtered itself by category.
  if (pluginId === 'square') return <>{children}</>;
  if (pluginId === 'capabilities') pluginId = 'home';
  const u = user as MenuApprovalUser | null;
  const plugins = u?.plugins;
  // Workbench sections use the workbench approval scope (legacy flag as fallback).
  const menuApprovalMode = Boolean(u?.menu_approval_mode_workbench ?? u?.menu_approval_mode);
  if (!Array.isArray(plugins)) {
    return <>{children}</>;
  }
  if (menuApprovalMode && !plugins.includes(pluginId)) {
    return <Navigate to={`/menu-unavailable?plugin=${encodeURIComponent(pluginId)}`} replace />;
  }
  return <>{children}</>;
}
