import { beforeEach, describe, expect, it, vi } from "vitest";
const http = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock("@/controllers/request", () => ({ default: http }));
vi.mock("@/controllers/requestStream", () => ({ requestStream: vi.fn() }));
import { getAuditDepartments } from "./dshAuditDepartments";
import { saveAuditMode } from "./dshModelAudit";

beforeEach(() => vi.resetAllMocks());
describe("department audit HTTP contract", () => {
  it("scopes paged directory requests to the management tenant and abort signal", async () => {
    const signal = new AbortController().signal;
    const page = { version: 3, items: [], next_cursor: "20" };
    http.get.mockResolvedValue(page);
    expect(await getAuditDepartments(2, { parent_id: 10, cursor: "5" }, signal)).toEqual(page);
    expect(http.get).toHaveBeenCalledWith("/api/v1/dsh/admin/model-audit/settings/departments", {
      params: { tenant_id: 2, parent_id: 10, cursor: "5", limit: 50 }, signal,
    });
  });
  it.each([
    { version: 1, items: null, next_cursor: null },
    { version: -1, items: [], next_cursor: null },
    { version: 1, items: [], next_cursor: "not-a-cursor" },
    { version: 1, items: [{ department_id: 10, configured_mode: "INVALID" }], next_cursor: null },
  ])("rejects malformed directories instead of presenting them as empty (%j)", async (page) => {
    http.get.mockResolvedValue(page);
    await expect(getAuditDepartments(1, {})).rejects.toThrow("Invalid audit department page");
  });
  it("sends only changed departments and omits an unchanged company mode", async () => {
    const changes = [{ department_id: 10, mode: "INHERIT" as const }];
    await saveAuditMode(2, { mode: "METADATA", version: 4 }, undefined, changes);
    const [url, command] = http.put.mock.calls[0];
    expect(url).toBe("/api/v1/dsh/admin/model-audit/settings/2");
    expect(command).toEqual({ operation_id: expect.any(String), expected_version: 4, department_changes: changes });
    expect(command).not.toHaveProperty("mode");
  });
  it("sends a company change and explicit equal-mode department override atomically", async () => {
    await saveAuditMode(1, { mode: "OFF", version: 2 }, "METADATA", [{ department_id: 10, mode: "METADATA" }]);
    expect(http.put.mock.calls[0][1]).toMatchObject({ expected_version: 2, mode: "METADATA",
      department_changes: [{ department_id: 10, mode: "METADATA" }] });
  });
});
