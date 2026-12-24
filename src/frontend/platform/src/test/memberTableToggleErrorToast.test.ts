import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const readComponent = (name: string) => readFileSync(
  resolve(__dirname, "../pages/DepartmentPage/components", name + ".tsx"), "utf-8",
);
const table = readComponent("MemberTable");
const toggle = table.slice(table.indexOf("const handleToggleEnabled"), table.indexOf("const handleAdded"));

describe("MemberTable account status", () => {
  it("only updates the switch and shows success after the request succeeds", () => {
    const guard = toggle.indexOf("if (saved !== true) return");
    expect(toggle).toMatch(/await captureAndAlertRequestErrorHoc\(\s*disableUserApi\(.*\)\.then\(\(\) => true\)/);
    expect(guard).toBeGreaterThan(toggle.indexOf("disableUserApi("));
    expect(toggle.indexOf("setMembers(")).toBeGreaterThan(guard);
    expect(toggle.indexOf("toast(")).toBeGreaterThan(guard);
    expect(toggle.indexOf("onChanged()")).toBeGreaterThan(guard);
  });

  it("locks just the pending member until success or failure", () => {
    expect(readComponent("DepartmentMemberList")).toContain("pendingIds.has(m.user_id)");
    expect(toggle).toContain("pendingRef.current.has(id)");
    expect(toggle).toMatch(/finally\s*\{\s*pendingRef.current.delete\(id\)/);
  });
});
