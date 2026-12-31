import request from "@/controllers/request";
import type { AuditDepartmentPage } from "@/types/dshModelAudit";

export async function getAuditDepartments(
  tenantId: number,
  query: { parent_id?: number; keyword?: string; cursor?: string },
  signal?: AbortSignal,
): Promise<AuditDepartmentPage> {
  const page: AuditDepartmentPage = await request.get(
    "/api/v1/dsh/admin/model-audit/settings/departments",
    { params: { tenant_id: tenantId, ...query, limit: 50 }, signal },
  );
  const modes = ["OFF", "METADATA", "CONTENT"];
  if (
    !page || !Number.isSafeInteger(page.version) || page.version < 0 ||
    !Array.isArray(page.items) || page.items.length > 50 ||
    !(page.next_cursor === null || (typeof page.next_cursor === "string" && /^\d{1,19}$/.test(page.next_cursor))) ||
    !page.items.every((item) => item && Number.isSafeInteger(item.department_id) && item.department_id > 0 &&
      typeof item.name === "string" && typeof item.has_children === "boolean" &&
      ["INHERIT", ...modes].includes(item.configured_mode) && modes.includes(item.effective_mode) &&
      (item.inherited_from === null || (item.inherited_from &&
        ["TENANT", "DEPARTMENT"].includes(item.inherited_from.type) && Number.isSafeInteger(item.inherited_from.id))) &&
      Array.isArray(item.path) && item.path.every((part) => part && Number.isSafeInteger(part.department_id) &&
        part.department_id > 0 && typeof part.name === "string"))
  ) throw new Error("Invalid audit department page");
  return page;
}
