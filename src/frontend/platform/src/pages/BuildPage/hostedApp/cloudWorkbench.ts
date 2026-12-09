import type { HostedAppBoundWorkbench } from "@/controllers/API/hostedApp"

/**
 * F007 — the detail page rendered for a cloud workbench's service.
 *
 * Threaded as a prop rather than read from the route: the page itself has no
 * idea whether it was opened from 「构建 → 应用」 or from 「插件和工作台」, and
 * the enterprise workbench record (revision, disabled, tenant) is what every
 * cloud-mode action needs.
 */
export interface CloudWorkbenchContext {
  tenant: number
  workbench: HostedAppBoundWorkbench
  /** Re-read the workbench record after disable / enable / delete. */
  onChanged: () => void
}

export const WORKBENCH_TABLE_PATH = "/build/plugins?section=workbenches"
