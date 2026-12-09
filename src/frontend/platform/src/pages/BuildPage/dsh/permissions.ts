import type { User } from "@/types/api/user";

import { canManageWorkbenchConfig } from "@/pages/ModelPage/manage/permissions";

/**
 * Who may open "构建 → 插件和工作台": platform / tenant administrators, or any
 * employee whose role carries the `plugin_workbench` admin-console menu. The
 * menu is independent of `build`; tenant-wide install policy stays admin-only
 * (decided server-side, see `install_policy_editable` in the market context).
 */
export function canManagePluginWorkbench(user?: Partial<User> | null): boolean {
    if (!user) return false;
    return canManageWorkbenchConfig(user) || Boolean(user.web_menu?.includes("plugin_workbench"));
}
