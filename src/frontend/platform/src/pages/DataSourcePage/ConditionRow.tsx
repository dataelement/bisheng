import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import type { DataTable, RuleAttribute, RuleCondition, RuleOperator } from "@/controllers/API/dataSource";
import { Button, Input, Select, Textarea } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useTranslation } from "react-i18next";
import { attributesFor, isConditionValid, isMany, OPERATORS, takesNoValue, withOperator } from "./ruleModel";

interface ConditionRowProps {
  table: DataTable;
  condition: RuleCondition;
  /** null removes the condition. */
  onChange: (condition: RuleCondition | null) => void;
}

const FIXED = "fixed";

export function ConditionRow({ table, condition, onChange }: ConditionRowProps) {
  const { t } = useTranslation("dataSource");
  const labels = useSelectLabels();
  const { column, operator, attribute, values } = condition;
  const current = table.columns.find((item) => item.name === column);
  const options = table.columns
    .filter((item) => (!item.missing && item.kind !== "other") || item.name === column)
    .map((item) => ({
      value: item.name,
      label: item.label ? `${item.name} (${item.label})` : item.name,
      disabled: item.missing,
    }));
  const invalid = values.length > 0 && !isConditionValid(condition, table);
  const placeholder = t(
    current?.kind === "date" ? "dateFormat" : current?.kind === "datetime" ? "datetimeFormat" : isMany(operator) ? "onePerLine" : "value",
  );
  return (
    <div className="flex items-start gap-2">
      <div className="w-1/4 min-w-0">
        <Select {...labels} showSearch aria-label={t("column")} value={column} options={options}
          status={!current || current.missing ? "error" : undefined}
          onChange={(value) => onChange({ ...condition, column: String(value), values: [] })} />
      </div>
      <div className="w-32 shrink-0">
        <Select {...labels} aria-label={t("comparison")} value={operator}
          options={OPERATORS.map((value) => ({ value, label: t(`operator.${value}`) }))}
          onChange={(value) => onChange(withOperator(condition, value as RuleOperator))} />
      </div>
      {!takesNoValue(operator) && (
        <>
          <div className="w-44 shrink-0">
            <Select {...labels} aria-label={t("valueSource")} value={attribute ?? FIXED}
              options={[
                { value: FIXED, label: t("fixedValue") },
                ...attributesFor(operator).map((value) => ({ value, label: t(`attribute.${value}`) })),
              ]}
              onChange={(value) =>
                onChange({ ...condition, values: [], attribute: value === FIXED ? null : (value as RuleAttribute) })
              } />
          </div>
          {!attribute && (
            <div className="min-w-0 flex-1">
              {isMany(operator) ? (
                <Textarea rows={2} aria-label={t("value")} placeholder={placeholder} value={values.join("\n")}
                  status={invalid ? "error" : undefined}
                  onChange={(event) => onChange({ ...condition, values: event.target.value ? event.target.value.split("\n") : [] })} />
              ) : (
                <Input aria-label={t("value")} placeholder={placeholder} value={String(values[0] ?? "")}
                  status={invalid ? "error" : undefined}
                  onChange={(event) => onChange({ ...condition, values: event.target.value ? [event.target.value] : [] })} />
              )}
              {invalid && <p className="mt-1 text-xs text-destructive">{t("valueInvalid")}</p>}
            </div>
          )}
        </>
      )}
      <Button className="ml-auto" variant="text" color="default" iconOnly aria-label={t("remove")} onClick={() => onChange(null)}>
        <Outlined.Delete />
      </Button>
    </div>
  );
}
