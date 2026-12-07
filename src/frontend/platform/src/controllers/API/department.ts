import axios from "@/controllers/request"
import {
  DepartmentAdmin,
  DepartmentCreateForm,
  DepartmentDetail,
  DepartmentMember,
  DepartmentSearchResult,
  DepartmentTreeNode,
  DepartmentUpdateForm,
} from "@/types/api/department"

/** dept_id 常含 `BS@...`，必须编码进 URL path，否则部分代理/网关会误解析成 404 */
function depSeg(deptId: string): string {
  return encodeURIComponent(deptId)
}

// ── Lazy tree (F038) ───────────────────────────────────
// Per-layer browse / server-side search / locate-by-id, so large org trees never
// load all nodes at once. `parent_id=null` returns the root layer; nodes carry
// `has_children` for the expand arrow. `include_archived` is true only for the
// management nav tree (AC-16); pickers leave it false (archived not selectable).

export async function getDepartmentChildrenApi(
  parentId: number | null,
  includeArchived = false
): Promise<DepartmentTreeNode[]> {
  return await axios.get(`/api/v1/departments/children`, {
    params: {
      parent_id: parentId ?? undefined,
      include_archived: includeArchived,
    },
  })
}

export async function searchDepartmentsApi(
  keyword: string,
  includeArchived = false,
  limit = 50
): Promise<DepartmentSearchResult> {
  return await axios.get(`/api/v1/departments/search`, {
    params: { keyword, include_archived: includeArchived, limit },
  })
}

/** Locate/reveal a (possibly deep) department by its internal id → a pruned tree
 *  from the visible root down to it, for echoing a selected value. */
export async function getDepartmentPathTreeApi(
  deptInternalId: number,
  includeArchived = false
): Promise<DepartmentSearchResult> {
  return await axios.get(`/api/v1/departments/${deptInternalId}/path-tree`, {
    params: { include_archived: includeArchived },
  })
}

// ── CRUD ───────────────────────────────────────────────

export async function createDepartmentApi(
  data: DepartmentCreateForm
): Promise<Pick<DepartmentDetail, "id">> {
  return await axios.post(`/api/v1/departments/`, data)
}

export async function getDepartmentApi(
  deptId: string
): Promise<DepartmentDetail> {
  return await axios.get(`/api/v1/departments/${depSeg(deptId)}`)
}

export async function updateDepartmentApi(
  deptId: string,
  data: DepartmentUpdateForm
): Promise<any> {
  return await axios.put(`/api/v1/departments/${depSeg(deptId)}`, data)
}

export async function deleteDepartmentApi(deptId: string): Promise<any> {
  return await axios.delete(`/api/v1/departments/${depSeg(deptId)}`)
}

export async function purgeDepartmentApi(deptId: string): Promise<any> {
  return await axios.delete(`/api/v1/departments/${depSeg(deptId)}/purge`)
}

export async function restoreDepartmentApi(deptId: string): Promise<any> {
  return await axios.post(`/api/v1/departments/${depSeg(deptId)}/restore`)
}

// ── Mount as Child Tenant ──────────────────────────────
// mount-tenant uses the integer PK (not the BS@... business id) per
// `MountTenantRequest` on the backend; see tenant_mount.py:79.

export interface MountTenantPayload {
  // Optional: backend auto-generates ``t{dept_id}`` when omitted.
  tenant_code?: string
  tenant_name: string
  // Root model providers to share with the new tenant. A retry sends the same list.
  shared_server_ids?: number[]
}

export interface MountTenantResult {
  id: number
  tenant_code: string
  tenant_name: string
  parent_tenant_id: number
  status: string
  // System model settings slots that are still empty after the mount.
  model_settings_pending?: Array<{ key: string; slots: string[] }>
}

export async function mountTenantApi(
  deptIdInt: number,
  data: MountTenantPayload
): Promise<MountTenantResult> {
  return await axios.post(`/api/v1/departments/${deptIdInt}/mount-tenant`, data)
}

/** v2.5.1 收窄到唯一路径：资源迁回 Root + Child 归档。
 *
 * Returns ``migrated_counts`` mapping table → row count moved into Root.
 */
export async function unmountTenantApi(
  deptIdInt: number,
): Promise<{ tenant_id: number; migrated_counts: Record<string, number> }> {
  return await axios.delete(`/api/v1/departments/${deptIdInt}/mount-tenant`)
}

// ── Move ───────────────────────────────────────────────

export async function moveDepartmentApi(
  deptId: string,
  newParentId: number
): Promise<any> {
  return await axios.post(`/api/v1/departments/${depSeg(deptId)}/move`, {
    new_parent_id: newParentId,
  })
}

// ── Members ────────────────────────────────────────────

export async function getDepartmentMembersApi(
  deptId: string,
  params: {
    page: number
    limit: number
    keyword?: string
    is_primary?: number
    include_descendants?: boolean
    include_archived?: boolean
  }
): Promise<{ data: DepartmentMember[]; total: number; direct_total?: number }> {
  return await axios.get(`/api/v1/departments/${depSeg(deptId)}/members`, { params })
}

/** 全组织成员搜索（主属部门路径），可见范围与部门树一致 */
export interface GlobalMemberSearchRow {
  user_id: number
  user_name: string
  avatar?: string | null
  external_id?: string | null
  primary_department_dept_id: string
  primary_department_path: string
  /** false = 账号未启用（User.delete=1），与部门成员列表一致 */
  enabled?: boolean
}

export async function searchGlobalMembersApi(params: {
  keyword: string
  page?: number
  limit?: number
  rootDeptId?: number
}, config?: { signal?: AbortSignal }): Promise<{ data: GlobalMemberSearchRow[]; total: number }> {
  return await axios.get(`/api/v1/departments/search/global-members`, {
    params: {
      keyword: params.keyword,
      page: params.page ?? 1,
      limit: params.limit ?? 20,
      root_dept_id: params.rootDeptId,
    },
    signal: config?.signal,
  })
}

export async function addDepartmentMembersApi(
  deptId: string,
  data: { user_ids: number[]; is_primary: number }
): Promise<any> {
  return await axios.post(`/api/v1/departments/${depSeg(deptId)}/members`, data)
}

export async function removeDepartmentMemberApi(
  deptId: string,
  userId: number
): Promise<any> {
  return await axios.delete(`/api/v1/departments/${depSeg(deptId)}/members/${userId}`)
}

export type DepartmentMemberEditMode = "affiliate" | "local_primary" | "synced_primary"

export type DepartmentMemberEditForm = {
  edit_mode: DepartmentMemberEditMode
  user: {
    user_id: number
    user_name: string
    person_id: string
    source: string
  }
  context: { dept_id: string; name: string; is_primary: number }
  primary_department: null | {
    id: number
    dept_id: string
    name: string
    role_ids: number[]
  }
  can_change_primary: boolean
  policy_editable?: boolean
  role_apply_status?: "APPLICABLE" | "NOT_APPLICABLE_CROSS_TENANT"
  role_binding_mode?: "PERSON_IN_HOME_TENANT"
  affiliate_rows: { dept_id: string; name: string; role_ids: number[]; policy_editable?: boolean }[]
  assignable_roles_catalog: Record<
    string,
    { id: number; role_name: string; role_type?: string; department_id?: number | null }[]
  >
  context_role_ids: number[]
  assigned_roles?: {
    id: number
    role_name: string
    scope: "global" | "tenant" | "other_tenant"
    department_scoped: boolean
    assignable: boolean
    revocable: boolean
  }[]
  manageable_groups: { id: number; group_name: string; visibility?: string }[]
  current_group_ids: number[]
  locked_group_ids: number[]
}

export async function getDepartmentMemberEditFormApi(
  deptId: string,
  userId: number
): Promise<DepartmentMemberEditForm> {
  return await axios.get(
    `/api/v1/departments/${depSeg(deptId)}/members/${userId}/edit-form`
  )
}

export async function applyDepartmentMemberEditApi(
  deptId: string,
  userId: number,
  body: {
    user_name?: string | null
    primary_department_id?: number | null
    group_ids?: number[] | null
    context_role_ids?: number[] | null
    primary_role_ids?: number[] | null
    affiliate_roles?: { dept_id: string; role_ids: number[] }[] | null
    revoke_role_ids?: number[]
  }
): Promise<void> {
  await axios.post(
    `/api/v1/departments/${depSeg(deptId)}/members/${userId}/apply-edit`,
    body
  )
}

export async function checkDepartmentMemberDeleteApi(
  deptId: string,
  userId: number
): Promise<{
  has_assets: boolean
  counts: { knowledge_spaces: number; flows: number; assistants: number }
}> {
  return await axios.get(
    `/api/v1/departments/${depSeg(deptId)}/members/${userId}/delete-check`
  )
}

export async function deleteDepartmentLocalMemberApi(
  deptId: string,
  userId: number
): Promise<void> {
  await axios.delete(
    `/api/v1/departments/${depSeg(deptId)}/members/${userId}/local-account`
  )
}

export async function getDepartmentAssignableRolesApi(
  deptId: string
): Promise<{ id: number; role_name: string; role_type: string; department_id?: number | null }[]> {
  return await axios.get(`/api/v1/departments/${depSeg(deptId)}/assignable-roles`)
}

export async function createDepartmentLocalMemberApi(
  deptId: string,
  data: { user_name: string; person_id: string; password: string; role_ids: number[] }
): Promise<{ user_id: number; user_name: string; person_id: string; dept_id: string }> {
  // dept_id 放 body，避免路径含 BS@ 时部分网关/反代误解析为 404（与 POST .../{dept_id}/local-members 等价）
  return await axios.post(`/api/v1/departments/local-members`, {
    dept_id: deptId,
    ...data,
  })
}

// ── Admins ─────────────────────────────────────────────

export async function getDepartmentAdminsApi(
  deptId: string
): Promise<DepartmentAdmin[]> {
  return await axios.get(`/api/v1/departments/${depSeg(deptId)}/admins`)
}

export async function setDepartmentAdminsApi(
  deptId: string,
  userIds: number[]
): Promise<DepartmentAdmin[]> {
  return await axios.put(`/api/v1/departments/${depSeg(deptId)}/admins`, {
    user_ids: userIds,
  })
}
