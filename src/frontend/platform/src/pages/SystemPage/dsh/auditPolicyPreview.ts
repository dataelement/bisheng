import type { AuditDepartment, AuditDepartmentChange, AuditMode } from "@/types/dshModelAudit";

/** Preview loaded paths only; the server remains authoritative after saving. */
export function previewDepartmentMode(
  node: AuditDepartment, nodes: Record<number, AuditDepartment>,
  changes: Record<number, AuditDepartmentChange>, rootMode: AuditMode, savedRootMode: AuditMode,
): AuditMode | undefined {
  if (rootMode === "OFF") return "OFF";
  for (const part of [...node.path].reverse()) {
    const known = part.department_id === node.department_id ? node : nodes[part.department_id];
    const configured = changes[part.department_id]?.mode ?? known?.configured_mode;
    if (configured && configured !== "INHERIT") return configured;
    if (!known) {
      // Search may return a path whose ancestors have not been expanded.
      if (rootMode === savedRootMode && node.configured_mode === "INHERIT" &&
        !node.path.some((ancestor) => changes[ancestor.department_id])) return node.effective_mode;
      return undefined;
    }
  }
  return rootMode;
}
