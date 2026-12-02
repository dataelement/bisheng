// Existing management-view HTTP contract. Only global super admins may
// change the selection; authenticated users can read their confirmed scope.

import axios, { bootstrapManagementRequestScope } from "@/controllers/request"
import { announceManagementScope, beginManagementScopeSwitch, acceptManagementScope, managementRequestScope } from "@/controllers/managementScope"

export interface AdminScopeResponse {
  // A server response always names one concrete tenant; null is loading-only.
  scope_tenant_id: number | null
  // Kept for wire compatibility; request-local selections do not expire server-side.
  expires_at: string | null
}

/**
 * Select a concrete tenant for the caller's
 * management-view scope. The server writes an `admin.scope_switch` audit
 * row and returns the new state.
 *
 * @throws Response body `status_code` === 19701 when caller is not a
 *   global super admin (HTTP 403). The global axios response interceptor
 *   handles 403 routing.
 * @throws Response body `status_code` === 19702 when `tenantId` does not
 *   match any tenant row (HTTP 400).
 */
let switchInProgress: ReturnType<typeof beginManagementScopeSwitch> | null = null;

export async function setTenantScope(
  tenantId: number,
): Promise<AdminScopeResponse> {
  if (switchInProgress?.isCurrent()) throw Object.assign(new Error('management_scope_unavailable'), {status_code: 19705});
  const previous = managementRequestScope();
  const finishSwitch = beginManagementScopeSwitch();
  switchInProgress = finishSwitch;
  try {
    const confirmed: AdminScopeResponse = await axios.post("/api/v1/admin/tenant-scope", { tenant_id: tenantId }, {
      headers: previous === null ? {} : { 'X-Management-Tenant': String(previous) },
    });
    if (!finishSwitch.isCurrent() || confirmed.scope_tenant_id !== tenantId)
      throw Object.assign(new Error('management_scope_changed'), {status_code: 19704});
    announceManagementScope(tenantId);
    return confirmed;
  } catch (error) {
    if (finishSwitch.isCurrent()) acceptManagementScope(previous);
    throw error;
  } finally {
    finishSwitch();
    if (switchInProgress === finishSwitch) switchInProgress = null;
  }
}

/**
 * Read the confirmed request scope. A paused session uses a strict server GET;
 * an unavailable or expired selection rejects instead of creating a default.
 */
export async function getTenantScope(): Promise<AdminScopeResponse> {
  const proof = await bootstrapManagementRequestScope();
  return { ...proof, expires_at: null }
}
