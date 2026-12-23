import type {
  ColumnAccess,
  ColumnKind,
  DataRule,
  DataTable,
  RuleAttribute,
  RuleCondition,
  RuleOperator,
} from "@/controllers/API/dataSource";

const EQUALITY: RuleOperator[] = ["eq", "ne", "in", "not_in"];
const ORDER: RuleOperator[] = ["gt", "ge", "lt", "le"];
const EMPTINESS: RuleOperator[] = ["is_null", "not_null"];
export const OPERATORS: RuleOperator[] = [...EQUALITY, ...ORDER, ...EMPTINESS];

export const ATTRIBUTES: RuleAttribute[] = ["employee_id", "user_name", "department_name", "department_code", "group_name"];
/** One person can have several of these, so they only fit "in" and "not in" (AC-24). */
const MULTI_VALUE: RuleAttribute[] = ["department_name", "department_code", "group_name"];

export const isMany = (operator: RuleOperator) => operator === "in" || operator === "not_in";
export const takesNoValue = (operator: RuleOperator) => EMPTINESS.includes(operator);
export const attributesFor = (operator: RuleOperator) =>
  isMany(operator) ? ATTRIBUTES : ATTRIBUTES.filter((item) => !MULTI_VALUE.includes(item));

/** Keep only what still fits after the comparison changed. */
export function withOperator(condition: RuleCondition, operator: RuleOperator): RuleCondition {
  if (takesNoValue(operator)) return { ...condition, operator, values: [], attribute: null };
  const attribute = condition.attribute && attributesFor(operator).includes(condition.attribute) ? condition.attribute : null;
  return { ...condition, operator, attribute, values: isMany(operator) ? condition.values : condition.values.slice(0, 1) };
}

const validValue = (value: string | number, kind: ColumnKind) => {
  const text = String(value).trim();
  if (!text) return false;
  if (kind === "number") return Number.isFinite(Number(text));
  if (kind === "date") return /^\d{4}-\d{2}-\d{2}$/.test(text) && !Number.isNaN(Date.parse(text));
  if (kind === "datetime") return /^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$/.test(text) && !Number.isNaN(Date.parse(text));
  return true;
};

export function isConditionValid(condition: RuleCondition, table: DataTable): boolean {
  const column = table.columns.find((item) => item.name === condition.column);
  if (!column || column.missing || column.kind === "other") return false;
  if (takesNoValue(condition.operator) || condition.attribute) return true;
  return condition.values.length > 0 && condition.values.every((value) => validValue(value, column.kind));
}

export function isRuleValid(rule: DataRule, table: DataTable): boolean {
  const { subjects, all_rows, conditions } = rule.body;
  return subjects.length > 0 && (all_rows || (conditions.length > 0 && conditions.every((item) => isConditionValid(item, table))));
}

export const accessOf = (rule: DataRule, column: string): ColumnAccess => rule.body.columns[column] ?? "hidden";

export const emptyRule = (table: DataTable): DataRule => ({
  name: "",
  body: {
    subjects: [],
    all_rows: true,
    match: "all",
    conditions: [],
    columns: Object.fromEntries(table.columns.filter((item) => !item.missing).map((item) => [item.name, "visible"])),
  },
});

export function moved<T>(items: T[], from: number, to: number): T[] {
  const next = [...items];
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}
