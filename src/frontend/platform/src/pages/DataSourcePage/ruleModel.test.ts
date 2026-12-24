import type { DataRule, DataTable, RuleCondition } from "@/controllers/API/dataSource";
import { expect, it } from "vitest";
import { accessOf, attributesFor, isRuleValid, moved, withOperator } from "./ruleModel";

const column = (name: string, kind: string, missing = false) => ({ name, kind, missing, type: "", label: "", description: "", is_new: false });
const table = { columns: [column("dept", "text"), column("cost", "number"), column("day", "date"), column("gone", "text", true)] } as DataTable;
const condition = (patch: Partial<RuleCondition>): RuleCondition => ({ column: "dept", operator: "eq", values: ["a"], attribute: null, ...patch });
const rule = (conditions: RuleCondition[] | null, subjects = [{ type: "everyone" as const, id: null, include_children: false }]): DataRule => ({
  name: "",
  body: { subjects, all_rows: !conditions, match: "all", conditions: conditions ?? [], columns: { dept: "visible" } },
});

it("needs someone to apply to and at least one complete condition", () => {
  expect(isRuleValid(rule(null), table)).toBe(true);
  expect(isRuleValid(rule(null, []), table)).toBe(false);
  expect(isRuleValid(rule([]), table)).toBe(false);
  expect(isRuleValid(rule([condition({ values: [] })]), table)).toBe(false);
  expect(isRuleValid(rule([condition({ column: "gone" })]), table)).toBe(false);
  expect(isRuleValid(rule([condition({ values: [], attribute: "employee_id" })]), table)).toBe(true);
});

it("checks a value against the column type", () => {
  const valid = (name: string, value: string) => isRuleValid(rule([condition({ column: name, values: [value] })]), table);
  expect(valid("cost", "12.5")).toBe(true);
  expect(valid("cost", "abc")).toBe(false);
  expect(valid("day", "2026-01-31")).toBe(true);
  expect(valid("day", "31/01/2026")).toBe(false);
});

it("drops what the new comparison cannot take", () => {
  expect(withOperator(condition({}), "is_null").values).toEqual([]);
  expect(withOperator(condition({ operator: "in", values: ["a", "b"] }), "eq").values).toEqual(["a"]);
  expect(withOperator(condition({ operator: "in", values: [], attribute: "group_name" }), "eq").attribute).toBeNull();
  expect(attributesFor("eq")).toEqual(["employee_id", "user_name"]);
});

it("treats a column the rule does not mention as hidden, and reorders without losing rules", () => {
  expect(accessOf(rule(null), "cost")).toBe("hidden");
  expect(moved(["a", "b", "c"], 2, 1)).toEqual(["a", "c", "b"]);
});
