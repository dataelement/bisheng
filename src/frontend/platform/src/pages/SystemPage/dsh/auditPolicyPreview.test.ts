import { describe, expect, it } from "vitest";
import type { AuditDepartment } from "@/types/dshModelAudit";
import { previewDepartmentMode } from "./auditPolicyPreview";
const parent: AuditDepartment = { department_id: 10, parent_id: null, name: "Parent", has_children: true,
  configured_mode: "OFF", effective_mode: "OFF", inherited_from: null, path: [{ department_id: 10, name: "Parent" }] };
const child: AuditDepartment = { ...parent, department_id: 11, parent_id: 10, name: "Child", has_children: false,
  configured_mode: "INHERIT", path: [...parent.path, { department_id: 11, name: "Child" }] };
describe("audit policy preview follows confirmed rules", () => {
  it("does not cap a child's explicit CONTENT mode at its parent's OFF", () => {
    expect(previewDepartmentMode(child, { 10: parent }, { 11: { department_id: 11, mode: "CONTENT" } }, "METADATA", "METADATA")).toBe("CONTENT");
  });
  it("lets company OFF override every explicit selection", () => {
    expect(previewDepartmentMode(child, { 10: parent }, { 11: { department_id: 11, mode: "CONTENT" } }, "OFF", "METADATA")).toBe("OFF");
  });
  it("previews a changed ancestor for visible inheriting children", () => {
    expect(previewDepartmentMode(child, { 10: parent }, { 10: { department_id: 10, mode: "CONTENT" } }, "METADATA", "METADATA")).toBe("CONTENT");
  });
  it("does not guess when a search path has unknown parent settings", () => {
    expect(previewDepartmentMode(child, {}, { 11: { department_id: 11, mode: "INHERIT" } }, "CONTENT", "METADATA")).toBeUndefined();
    expect(previewDepartmentMode(child, {}, {}, "METADATA", "METADATA")).toBe("OFF");
  });
});
