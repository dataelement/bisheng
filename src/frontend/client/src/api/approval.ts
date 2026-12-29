// @ts-strict-ignore
import request from "./request";

interface ApiResponse<T> {
  status_code: number;
  status_message: string;
  data: T;
}

export type ApprovalCenterTab = "my_tasks" | "my_requests";

export interface ApprovalTaskItem {
  task_id?: number;
  id?: number;
  instance_id?: number;
  scenario_code?: string;
  scenario_name?: string;
  business_name?: string;
  status?: string;
  instance_status?: string;
  grant_revoked?: boolean;
  current_node_name?: string | null;
  applicant_user_name?: string;
  applicant_department_id?: number | null;
  applicant_department_name?: string | null;
  // task-level fields (when inside ApprovalInstanceDetail.tasks)
  approver_user_id?: number;
  approver_user_name?: string | null;
  node_name?: string | null;
  node_order?: number;
  node_mode?: string;
  comment?: string | null;
  create_time?: string;
  update_time?: string;
}

export interface ApprovalInstanceItem {
  instance_id?: number;
  id?: number;
  scenario_code?: string;
  scenario_name?: string;
  business_name?: string;
  status?: string;
  grant_revoked?: boolean;
  applicant_user_name?: string;
  applicant_department_id?: number | null;
  applicant_department_name?: string | null;
  current_node_name?: string | null;
  current_approver_names?: string | null;
  create_time?: string;
  update_time?: string;
}

export interface AppCurrentVisibility {
  state: 'available' | 'unavailable' | 'deleted';
  checked_at?: string;
  owner_only?: boolean | null;
  admin_implicit_access?: boolean;
  subjects: { type: 'user' | 'department' | 'user_group'; id: string; name: string; userset_relation?: 'member' | 'admin' | 'subtree_member'; include_children?: boolean }[];
}

export interface ApprovalTaskDetail extends ApprovalTaskItem {
  current_visibility?: AppCurrentVisibility;
  release_outcome?: 'maintenance' | 'failed';
  comment?: string | null;
  reason?: string | null;
  detail_snapshot?: Record<string, any>;
  payload_snapshot?: Record<string, any>;
  detail?: Record<string, any>;
  flow_nodes?: ApprovalFlowNode[];
  tasks?: ApprovalTaskItem[];
  action_logs?: Array<{
    id?: number;
    action?: string;
    operator_user_name?: string;
    create_time?: string;
    detail?: Record<string, any>;
  }>;
}

export interface ApprovalFlowNode {
  node_code?: string;
  node_name?: string;
  node_order?: number;
  node_mode?: string;
}

export interface ApprovalInstanceDetail extends ApprovalInstanceItem {
  current_visibility?: AppCurrentVisibility;
  release_outcome?: 'maintenance' | 'failed';
  reason?: string | null;
  granted_keys?: string[];
  revoked_keys?: string[];
  payload_snapshot?: Record<string, any>;
  detail_snapshot?: Record<string, any>;
  tasks?: ApprovalTaskItem[];
  flow_nodes?: ApprovalFlowNode[];
  action_logs?: Array<{
    id?: number;
    action?: string;
    operator_user_name?: string;
    create_time?: string;
    detail?: Record<string, any>;
  }>;
}

export class ApprovalApiError extends Error {
  statusCode: number;
  statusMessage: string;
  constructor(statusCode: number, statusMessage: string) {
    super(statusMessage);
    this.statusCode = statusCode;
    this.statusMessage = statusMessage;
  }
}

function unwrapPayload<T>(response: ApiResponse<T> | T): T {
  const apiResp = response as ApiResponse<T>;
  if (apiResp?.status_code != null && apiResp.status_code !== 200) {
    throw new ApprovalApiError(apiResp.status_code, apiResp.status_message || String(apiResp.status_code));
  }
  return (apiResp?.data ?? response) as T;
}

function unwrapPaged<T>(response: any): { data: T[]; total: number } {
  if (response?.status_code != null && response.status_code !== 200) {
    throw new ApprovalApiError(response.status_code, response.status_message || String(response.status_code));
  }
  const payload = response?.data ?? response ?? {};
  return {
    data: Array.isArray(payload?.data) ? payload.data : [],
    total: Number(payload?.total ?? 0),
  };
}

/** Number of approval tasks still waiting on the current user. Drives the entry badge. */
export async function getMyPendingApprovalCountApi(): Promise<number> {
  const response = await request.get<ApiResponse<{ count: number }>>("/api/v1/approval/my-tasks/pending-count");
  const payload = unwrapPayload<{ count: number }>(response);
  return Number(payload?.count ?? 0);
}

export async function listMyApprovalTasksApi(): Promise<{ data: ApprovalTaskItem[]; total: number }> {
  const response = await request.get<ApiResponse<{ data: ApprovalTaskItem[]; total: number }>>(
    "/api/v1/approval/my-tasks",
  );
  return unwrapPaged<ApprovalTaskItem>(response);
}

export async function getMyApprovalTaskDetailApi(taskId: number): Promise<ApprovalTaskDetail> {
  const response = await request.get<ApiResponse<ApprovalTaskDetail>>(`/api/v1/approval/my-tasks/${taskId}`);
  return unwrapPayload(response);
}

export async function decideApprovalTaskApi(
  taskId: number,
  data: { action: "approve" | "reject"; comment?: string },
): Promise<ApprovalTaskDetail> {
  const response = await request.post<ApiResponse<ApprovalTaskDetail>>(
    `/api/v1/approval/tasks/${taskId}/decision`,
    data,
  );
  return unwrapPayload(response);
}

export async function listMyApprovalRequestsApi(): Promise<{ data: ApprovalInstanceItem[]; total: number }> {
  const response = await request.get<ApiResponse<{ data: ApprovalInstanceItem[]; total: number }>>(
    "/api/v1/approval/my-requests",
  );
  return unwrapPaged<ApprovalInstanceItem>(response);
}

export async function getApprovalInstanceDetailApi(instanceId: number): Promise<ApprovalInstanceDetail> {
  const response = await request.get<ApiResponse<ApprovalInstanceDetail>>(`/api/v1/approval/instances/${instanceId}`);
  return unwrapPayload(response);
}

export async function withdrawApprovalInstanceApi(
  instanceId: number,
  data: { reason?: string },
): Promise<ApprovalInstanceDetail> {
  const response = await request.post<ApiResponse<ApprovalInstanceDetail>>(
    `/api/v1/approval/instances/${instanceId}/withdraw`,
    data,
  );
  return unwrapPayload(response);
}

export async function checkMenuAccessPendingApi(menuKey: string): Promise<{ has_pending: boolean; instance_id: number | null; status: string | null }> {
  const response = await request.get<ApiResponse<{ has_pending: boolean; instance_id: number | null; status: string | null }>>(
    `/api/v1/approval/menu-access/pending-check?menu_key=${encodeURIComponent(menuKey)}`,
  );
  return unwrapPayload(response);
}

export async function applyMenuAccessApi(data: {
  menu_key: string;
  menu_name: string;
  reason?: string;
}): Promise<Record<string, any>> {
  const response = await request.post<ApiResponse<Record<string, any>>>(
    "/api/v1/approval/menu-access/apply",
    data,
  );
  return unwrapPayload(response);
}

export async function revokeMenuAccessGrantApi(
  instanceId: number,
  data: { reason: string },
): Promise<Record<string, any>> {
  const response = await request.post<ApiResponse<Record<string, any>>>(
    `/api/v1/approval/menu-access/${instanceId}/revoke-grant`,
    data,
  );
  return unwrapPayload(response);
}
