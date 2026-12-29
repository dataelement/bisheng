/**
 * F054 hosted applications — every HTTP call the platform UI makes for them.
 *
 * Three things about this module are load bearing:
 *
 * - **One place for the wire shapes.** The card's read-only version dropdown,
 *   the detail page's version tab and the publish tab all consume the same
 *   payloads; letting each invent its own shape is how the three drift.
 * - **Refusals arrive inside a 200 envelope.** The backend answers "you may not
 *   read these logs" with business code 16161, never HTTP 403/404, because the
 *   platform response interceptor turns a 403/404 on a GET into a full-page
 *   redirect to `/403` — one forbidden tab would cost the whole detail page.
 *   Reads that a non-owner can legitimately hit therefore pass `silent: true`
 *   so the caller receives the envelope and can render an inline notice.
 * - **`entry_url` is the backend's configured address.** Browser surfaces use
 *   the current origin and deployment prefix for the app route; API/CLI
 *   consumers can keep using this configured full address.
 */
import axios from "@/controllers/request"
import { isApiError } from "@bisheng/api-client"

/** The five application states (design D8 / AC-03). */
export type HostedAppState =
  "draft" | "online" | "pending_capacity" | "stopped" | "deleted"

/** Instance phase reported by the orchestrator — deployment-shape agnostic. */
export type HostedAppPhase =
  | "pending"
  | "building"
  | "starting"
  | "running"
  | "unhealthy"
  | "stopped"
  | "failed"

export type HostedAppAction = 'visible' | 'edit' | 'manage_permission' | 'delete' | 'publish' | 'unpublish'

/** F007: the enterprise workbench a cloud workbench's service is bound to. */
export interface HostedAppBoundWorkbench {
  id: string
  revision: number
  package_name: string
  workbench_key: string | null
  legacy_id: string | null
  identity_kind: "repository" | "legacy"
  display_name: string
  current_version: { id: string; version: string }
  source: "import" | "cloud"
  publisher_user_id: number | null
  publisher_name: string | null
  disabled: boolean
  review_state: "approved" | "pending" | "rejected"
  updated_at: string
  star_count?: number
  download_count?: number
}

export interface HostedAppDetail {
  allowed_actions?: HostedAppAction[]
  app_id: string
  /** F005: `workbench` is the cloud service of a cloud workbench. */
  kind?: "app" | "workbench"
  workbench?: HostedAppBoundWorkbench | null
  slug: string
  name: string
  description: string | null
  logo: string | null
  state: HostedAppState
  owner_user_id: number
  tenant_id: number
  current_version_id: string | null
  pending_version_id: string | null
  /** Configured full address; browser links follow the current browser origin. */
  entry_url: string
  create_time: string | null
  update_time: string | null
}

export interface HostedAppInstance {
  instance_id: string | null
  phase: HostedAppPhase
  health: string | null
  current_version_id: string | null
  started_at: string | null
  restart_count: number | null
  last_probe_at: string | null
  observation_state?: 'current' | 'no_execution' | 'execution_missing'
}

export interface HostedAppVersion {
  release_notes?: string | null
  version_id: string
  version_no: number
  kind: "initial" | "iteration"
  terminal_state: "online" | "rejected" | "withdrawn" | null
  approval_status?: string | null
  deployment_status?: string | null
  submitted_at: string | null
  is_current: boolean
  is_pending: boolean
  /** F009 — the workbench package of a cloud workbench release; `null` for an application. */
  package_name?: string | null
  package_version?: string | null
}

/** `lines` are the application's own stdout/stderr, newest last. */
export interface HostedAppLogs {
  lines: string[]
}

export interface HostedAppPreflightItem {
  name: string
  ok: boolean
  detail?: string
}

export interface HostedAppRuntimeStatus {
  backend_available: boolean
  supported_runtimes: string[]
  capacity: Record<string, unknown>
  preflight: HostedAppPreflightItem[]
}

/**
 * Result of a state action.
 *
 * `ok: false` is still a *successful request*: "parked for capacity" and "start
 * failed" are outcomes the UI has to render, and they carry `state` + `reason`.
 * Treating them as errors would drop both.
 */
export interface HostedAppActionResult {
  app_id: string
  state: HostedAppState
  ok: boolean
  reason: string | null
  version_id: string | null
  detail?: Record<string, unknown> | null
}

export interface HostedAppMetaPatch {
  name?: string
  description?: string
  /** MinIO object name, never a presigned URL. */
  logo?: string
}

export interface HostedAppLogQuery {
  /** 1–5000, backend default 500. */
  tail?: number
  /** Epoch seconds, or a relative window such as `30m` / `2h` / `7d`. */
  since?: string
  /** Case-insensitive substring, filtered after `tail`. */
  keyword?: string
}

/** Shared with `hostedAppData.ts`, which carries the data-plane calls of the same resource. */
export const APPS_BASE = "/api/v1/apps"

// ---------------------------------------------------------------------------
// reads
// ---------------------------------------------------------------------------

export async function getHostedAppApi(appId: string): Promise<HostedAppDetail> {
  return await axios.get(`${APPS_BASE}/${appId}`, { silent: true })
}

export async function getHostedAppInstanceApi(
  appId: string,
): Promise<HostedAppInstance> {
  return await axios.get(`${APPS_BASE}/${appId}/instance`, { silent: true })
}

/**
 * One page of the version list, in the `{ data, total }` envelope `useTable`
 * consumes. `total` counts every version, not the page.
 */
export interface HostedAppVersionPage {
  data: HostedAppVersion[]
  total: number
}

export interface HostedAppVersionPageQuery {
  /** 1-based; backend default 1. */
  page?: number
  /** 1–200. Omitted, the backend answers with the whole list. */
  pageSize?: number
}

/**
 * `GET /api/v1/apps/{id}/versions` — read-only version list, newest first.
 *
 * The wire shape is always `{ data, total }`; without `pageSize` the backend
 * sends every version and `total` equals `data.length`. The source is
 * `app_version`. It is *not* the `version_list` the app list attaches to flow
 * rows — that one is always empty for a hosted app, and the component built
 * for it writes back to a workflow when a version is picked.
 */
export async function getHostedAppVersionPageApi(
  appId: string,
  query: HostedAppVersionPageQuery = {},
): Promise<HostedAppVersionPage> {
  const params = new URLSearchParams()
  if (query.page !== undefined) params.set("page", String(query.page))
  if (query.pageSize !== undefined)
    params.set("page_size", String(query.pageSize))
  const qs = params.toString()
  return await axios.get(
    `${APPS_BASE}/${appId}/versions${qs ? `?${qs}` : ""}`,
    { silent: true },
  )
}

/**
 * The whole version list, newest first — the unpaged read for surfaces that
 * need every row (the card dropdown looks for the running version, which a
 * page may not contain). Same endpoint as `getHostedAppVersionPageApi`, with
 * the envelope unwrapped.
 */
export async function getHostedAppVersionsApi(
  appId: string,
): Promise<HostedAppVersion[]> {
  const page: HostedAppVersionPage | undefined = await axios.get(
    `${APPS_BASE}/${appId}/versions`,
    { silent: true },
  )
  return page?.data ?? []
}

export async function getHostedAppLogsApi(
  appId: string,
  query: HostedAppLogQuery = {},
): Promise<HostedAppLogs> {
  const params = new URLSearchParams()
  if (query.tail !== undefined) params.set("tail", String(query.tail))
  if (query.since) params.set("since", query.since)
  if (query.keyword) params.set("keyword", query.keyword)
  const qs = params.toString()
  return await axios.get(`${APPS_BASE}/${appId}/logs${qs ? `?${qs}` : ""}`, {
    silent: true,
  })
}

/** Super admin only; describes the host, not one application. */
export async function getHostedAppRuntimeStatusApi(): Promise<HostedAppRuntimeStatus> {
  return await axios.get(`${APPS_BASE}/runtime-status`, { silent: true })
}

export async function listHostedAppsApi(): Promise<HostedAppDetail[]> {
  return await axios.get(APPS_BASE, { silent: true })
}

// ---------------------------------------------------------------------------
// writes
// ---------------------------------------------------------------------------

/** AC-06 — metadata only: no state change, no version record. */
export async function updateHostedAppMetaApi(
  appId: string,
  patch: HostedAppMetaPatch,
): Promise<HostedAppDetail> {
  return await axios.patch(`${APPS_BASE}/${appId}`, patch)
}

export async function deleteHostedAppApi(
  appId: string,
): Promise<HostedAppActionResult> {
  return await axios.delete(`${APPS_BASE}/${appId}`, { showError: false })
}

export async function publishHostedAppApi(
  appId: string,
): Promise<HostedAppActionResult> {
  return await axios.post(`${APPS_BASE}/${appId}/actions/publish`)
}

/** Retry a parked application without a second approval. */
export async function manualPublishHostedAppApi(
  appId: string,
): Promise<HostedAppActionResult> {
  return await axios.post(`${APPS_BASE}/${appId}/actions/manual-publish`, undefined, { showError: false })
}

export async function stopHostedAppApi(
  appId: string,
): Promise<HostedAppActionResult> {
  return await axios.post(`${APPS_BASE}/${appId}/actions/stop`, undefined, { showError: false })
}

export async function resumeHostedAppApi(
  appId: string,
): Promise<HostedAppActionResult> {
  return await axios.post(`${APPS_BASE}/${appId}/actions/resume`, undefined, { showError: false })
}

// ---------------------------------------------------------------------------
// publish pipeline (F055)
// ---------------------------------------------------------------------------

/** Why an approved application is parked instead of running. */
export type HostedAppPendingReason = "capacity" | "deploy_failed"

/**
 * Approval-instance status, mirroring the approval centre's own vocabulary.
 *
 * The union is written out so the card's label map is exhaustive, but the
 * payload field stays widened to `string`: the approval centre owns these
 * values and may add one, and a status the card cannot name must degrade to a
 * neutral label rather than render nothing.
 */
export type HostedAppApprovalStatus =
  | "pending"
  | "approved"
  | "executing"
  | "executed"
  | "rejected"
  | "exception"
  | "withdrawn"
  | "cancelled"
  | "execute_failed"

export interface HostedAppApproval {
  instance_id: number
  status: HostedAppApprovalStatus | string
  /**
   * The version under review. `pending_version` stays null until approval, so
   * this is the only handle the owner's preview has on it (RT-03 AC 11).
   */
  version_id: string | null
  submitted_at: string | null
  decided_at: string | null
  /** Sent in full by the backend, and rendered in full here (AC-33). */
  reject_reason: string | null
  approver_names: string[]
}

export interface HostedAppDeploymentRef {
  id: string | null
  stage: string | null
  status: string | null
  failure: Record<string, unknown> | null
}

export interface HostedAppTier {
  code: string | null
  name: string | null
  cpu_millicores: number | null
  memory_mb: number | null
  enabled?: boolean
}

/** One structural difference of the pending release relative to the online version. */
export interface HostedAppSchemaChangeItem {
  table: string
  /** `null` for table-level operations (`add_table` / `drop_table`). */
  column: string | null
  /** `add_table` | `drop_table` | `add_column` | `drop_column` | `modify_column`; unknown values render verbatim. */
  op: string
}

/**
 * What the pending release does to the declared application tables
 * (F055 AC-09, design §4.2 ②). `null` when nothing changes — a first publish,
 * an unchanged iteration, a failed attempt, or a release already online.
 * Breaking items (drop / modify) were confirmed by the publisher at submit
 * time; the face only shows them, it never asks.
 */
export interface HostedAppSchemaChange {
  has_breaking: boolean
  items: HostedAppSchemaChangeItem[]
}

/**
 * One declared platform capability of a release (F055 AC-61 / AC-63).
 *
 * `name` is what the owner wrote, resolved to a readable name where the
 * platform has one — a knowledge base's own name rather than its id. `revoked`
 * is computed per request, never stored: it says the capability no longer
 * resolves *right now*, with `reason` saying why (`revoked` gone or no longer
 * retrievable, `ambiguous` a bare name that now matches several).
 */
export interface HostedAppCapability {
  kind: "model" | "knowledge" | string
  name: string
  revoked: boolean
  reason: string
}

/**
 * `GET /api/v1/apps/{id}/publish-status` — the single release read model
 * (AC-38), shared with the MCP status tool.
 */
export interface HostedAppPublishStatus {
  app_id: string
  app_state: HostedAppState
  pending_reason: HostedAppPendingReason | null
  current_version: HostedAppVersion | null
  pending_version: HostedAppVersion | null
  deployment: HostedAppDeploymentRef | null
  approval: HostedAppApproval | null
  tier: HostedAppTier | null
  /** Declared platform capabilities of the release the owner is about to get. */
  capabilities: HostedAppCapability[]
  schema_change: HostedAppSchemaChange | null
  can: {
    withdraw: boolean
    /** RT-03 AC 11 — owner only, and only while the request is pending. */
    preview: boolean
    manual_publish: boolean
    /** AC-06 — always false while every application arrives through the CLI. */
    submit: boolean
  }
}

/**
 * Outcome of a pipeline manual publish.
 *
 * Not a `HostedAppActionResult`: this endpoint answers with the pipeline's own
 * `status` word (`online` / `pending_capacity` / `pending_deploy_failed`),
 * which carries the parked *reason* that `ok: false` alone would lose.
 */
export interface HostedAppPublishOutcome {
  status: "online" | "pending_capacity" | "pending_deploy_failed" | string
  app_id: string
  version_id: string
  app_state: HostedAppState
  reason?: string | null
}

/**
 * The release read model (AC-38).
 *
 * `silent: true` is mandatory. A viewer who is neither owner nor administrator
 * is refused with business code 16254 inside a 200 envelope; without `silent`
 * the interceptor swallows the code (the caller receives a bare message string)
 * and toasts on every page open, and any future 403/404 on this GET would
 * navigate the whole SPA to `/403` — losing the detail page over one card.
 */
export async function getPublishStatusApi(
  appId: string,
): Promise<HostedAppPublishStatus> {
  return await axios.get(`${APPS_BASE}/${appId}/publish-status`, {
    silent: true,
  })
}

/**
 * Retry a parked release through the pipeline (AC-32).
 *
 * Distinct from `manualPublishHostedAppApi`, which is F054's state action: this
 * one adds the owner-only pre-check and latches the version record's terminal
 * state, so it is what the publish face calls.
 */
export async function manualPublishViaPipelineApi(
  appId: string,
): Promise<HostedAppPublishOutcome> {
  return await axios.post(`${APPS_BASE}/${appId}/publish/manual-publish`)
}

/**
 * Withdraw an in-flight publish request (AC-34).
 *
 * Deliberately the approval centre's own endpoint rather than a publish-side
 * one: "only the applicant may withdraw" is already enforced there, and a
 * second endpoint would be a second place for that rule to drift.
 *
 * The body is required even when there is no reason — the endpoint declares a
 * pydantic model without a default, so a bodyless POST is a 422.
 */
export async function withdrawApprovalApi(
  appId: string,
  instanceId: number,
  reason?: string,
): Promise<unknown> {
  return await axios.post(
    `${APPS_BASE}/${appId}/withdraw`,
    { expected_instance_id: instanceId, ...(reason ? { reason } : {}) },
  )
}

// The version diff (T063 / T064) lives in `hostedAppReview.ts`, next door.

// ---------------------------------------------------------------------------
// F055 T065 — resource tier administration (system page, super admin only)
// ---------------------------------------------------------------------------

/**
 * Not under `/api/v1/apps`: F054's `GET /apps/{app_id}` is mounted first on the
 * backend and would swallow `/apps/resource-tiers` as an application id.
 */
const RESOURCE_TIERS_BASE = "/api/v1/resource-tiers"

/** One row of the admin list — the full `resource_tier` row plus its usage. */
export interface ResourceTierAdminItem {
  code: string
  name: string
  cpu_millicores: number
  memory_mb: number
  description: string | null
  enabled: boolean
  sort_order: number
  /** `COUNT(DISTINCT app_id)` over versions whose terminal state is `online`. */
  in_use_app_count: number
  /** The tier a manifest without `tier:` resolves to; it can be retuned but never disabled. */
  is_default: boolean
  update_time: string | null
}

/**
 * Inline-edit body. Only the fields sent are applied; `code` is never
 * editable (renaming would dangle every frozen `app_version.tier_id`).
 */
export interface ResourceTierPatch {
  name?: string
  cpu_millicores?: number
  memory_mb?: number
  description?: string | null
  /** `false` retires the tier for NEW publishes only; running apps keep running. */
  enabled?: boolean
}

export async function listResourceTiersApi(): Promise<ResourceTierAdminItem[]> {
  return await axios.get(RESOURCE_TIERS_BASE)
}

export async function updateResourceTierApi(
  code: string,
  patch: ResourceTierPatch,
): Promise<ResourceTierAdminItem> {
  return await axios.patch(`${RESOURCE_TIERS_BASE}/${code}`, patch)
}

// ---------------------------------------------------------------------------
// business-code helpers
// ---------------------------------------------------------------------------

/**
 * Codes the UI branches on. Everything else is a generic failure.
 *
 * Two bands, and they are not interchangeable: **161xx** is F054 (the hosted
 * application itself — state actions, logs, runtime layer), **162xx** is F055
 * (the publish pipeline — approval, version records, tiers). The same
 * condition genuinely exists in both — 16125 is "a state action was refused
 * for capacity", 16226 is "a publish parked for capacity" — and the copy
 * differs, so collapsing them would make one of the two messages wrong.
 */
export const HOSTED_APP_ERROR = {
  NOT_FOUND: 16101,
  STATE_CONFLICT: 16102,
  ONLINE_CANNOT_DELETE: 16104,
  OWNER_ONLY: 16105,
  MANAGE_FORBIDDEN: 16106,
  ORCHESTRATOR_UNAVAILABLE: 16121,
  CAPACITY_INSUFFICIENT: 16125,
  LOG_FORBIDDEN: 16161,
  // 16162–16167 — the data tab (AC-56). 16163 is an *empty state*, not a
  // failure: the app simply has not created its database yet.
  DATA_FORBIDDEN: 16162,
  DATA_NOT_READY: 16163,
  DATA_TABLE_NOT_FOUND: 16164,
  DATA_ROW_NOT_FOUND: 16165,
  DATA_INVALID: 16166,
  DATA_BUSY: 16167,
  LAYER_NOT_DEPLOYED: 16181,
  // 162xx — publish pipeline (F055).
  PUBLISH_LAYER_DISABLED: 16207,
  PUBLISH_CAPACITY_INSUFFICIENT: 16226,
  PUBLISH_APPROVAL_IN_FLIGHT: 16251,
  PUBLISH_PENDING_ONLINE: 16252,
  PUBLISH_VERSION_NOT_FOUND: 16253,
  PUBLISH_OWNER_ONLY: 16254,
  PUBLISH_STATE_CONFLICT: 16255,
  // 16256–16258 — the review face (snapshot browsing and the version diff).
  PUBLISH_SNAPSHOT_UNAVAILABLE: 16256,
  PUBLISH_REVIEW_FORBIDDEN: 16257,
  PUBLISH_SNAPSHOT_FILE_NOT_FOUND: 16258,
  // 1626x — resource tier administration (F055 T065).
  TIER_ADMIN_FORBIDDEN: 16260,
  TIER_NOT_FOUND: 16261,
  TIER_SPEC_INVALID: 16262,
  TIER_DEFAULT_CANNOT_DISABLE: 16263,
} as const

/**
 * Business code of a rejection raised by a `silent: true` call.
 *
 * Without `silent` the interceptor rejects with a plain message string and the
 * code is gone, which is why every read that needs to distinguish "forbidden"
 * from "broken" asks for the envelope.
 */
export function getHostedAppErrorCode(error: unknown): number | undefined {
  if (error && typeof error === "object" && "status_code" in error) {
    const code = (error as { status_code?: unknown }).status_code
    if (typeof code === "number") return code
  }
  return undefined
}

/** Human-readable text carried by a rejected envelope, if any. */
export function getHostedAppErrorMessage(error: unknown): string {
  if (isApiError(error)) return error.message
  if (error && typeof error === "object" && "status_message" in error) {
    const message = (error as { status_message?: unknown }).status_message
    if (typeof message === "string") return message
  }
  if (typeof error === "string") return error
  return ""
}
