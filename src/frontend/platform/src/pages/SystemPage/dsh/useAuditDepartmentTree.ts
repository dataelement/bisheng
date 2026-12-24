import { getAuditDepartments } from "@/controllers/API/dshAuditDepartments";
import type { AuditDepartment } from "@/types/dshModelAudit";
import { useCallback, useEffect, useRef, useState } from "react";

export type AuditBranch = { items: AuditDepartment[]; cursor: string | null; loading: boolean; failed: boolean };
export function useAuditDepartmentTree(tenantId: number, version: number, onStale: () => void) {
  const [branches, setBranches] = useState<Record<string, AuditBranch>>({});
  const [nodes, setNodes] = useState<Record<number, AuditDepartment>>({});
  const active = useRef(new Map<string, AbortController>());
  useEffect(() => {
    const requests = active.current;
    return () => { requests.forEach((controller) => controller.abort()); requests.clear(); };
  }, []);
  const load = useCallback(async (parentId?: number, cursor?: string, keyword?: string) => {
    const key = keyword ? "search" : String(parentId ?? "root");
    active.current.get(key)?.abort();
    const controller = new AbortController();
    active.current.set(key, controller);
    setBranches((old) => ({ ...old, [key]: {
      items: cursor ? old[key]?.items ?? [] : [], cursor: cursor ?? null, loading: true, failed: false,
    } }));
    try {
      const page = await getAuditDepartments(tenantId, { parent_id: parentId, cursor, keyword }, controller.signal);
      if (controller.signal.aborted) return;
      if (page.version !== version) onStale();
      setNodes((old) => ({ ...old, ...Object.fromEntries(page.items.map((node) => [node.department_id, node])) }));
      setBranches((old) => ({ ...old, [key]: {
        items: [...new Map([...(cursor ? old[key]?.items ?? [] : []), ...page.items].map((node) => [node.department_id, node])).values()],
        cursor: page.next_cursor, loading: false, failed: false,
      } }));
    } catch {
      if (!controller.signal.aborted) setBranches((old) => ({ ...old, [key]: { ...old[key], loading: false, failed: true } }));
    } finally {
      if (active.current.get(key) === controller) active.current.delete(key);
    }
  }, [tenantId, version, onStale]);
  const cancelSearch = useCallback(() => { active.current.get("search")?.abort(); }, []);
  return { branches, nodes, load, cancelSearch };
}
