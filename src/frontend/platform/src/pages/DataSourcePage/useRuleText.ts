import type { DataRule, DataTable, RuleSubject } from "@/controllers/API/dataSource";
import { useTranslation } from "react-i18next";

/** One-line descriptions of a rule, for the list. */
export function useRuleText() {
  const { t } = useTranslation("dataSource");
  const subject = (item: RuleSubject) => {
    if (item.type === "everyone") return t("subject.everyone");
    const name = item.name || t("subject.unknown");
    return item.type === "department" && item.include_children ? t("subject.withChildren", { name }) : name;
  };
  const rows = ({ body }: DataRule, table: DataTable) =>
    body.all_rows
      ? t("allRows")
      : body.conditions
          .map((item) =>
            [
              table.columns.find((column) => column.name === item.column)?.label || item.column,
              t(`operator.${item.operator}`),
              item.attribute ? t(`attribute.${item.attribute}`) : item.values.join(", "),
            ].join(" ").trim(),
          )
          .join(t(body.match === "all" ? "and" : "or"));
  return { subject, rows };
}
