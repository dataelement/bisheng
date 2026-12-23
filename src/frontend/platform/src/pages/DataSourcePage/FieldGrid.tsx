import type { DataColumn, DataRule } from "@/controllers/API/dataSource";
import { Tag } from "@bisheng/ui";
import { useTranslation } from "react-i18next";
import { ACCESS, AccessIcon } from "./AccessIcon";
import { QuietInput } from "./QuietInput";
import { accessOf } from "./ruleModel";

interface FieldGridProps {
  columns: DataColumn[];
  rules: DataRule[];
  pointed: number | null;
  onPoint: (index: number | null) => void;
  onColumn: (name: string, key: "label" | "description", value: string) => void;
  onEditRule: (index: number) => void;
}

const HEAD = "h-10 whitespace-nowrap bg-fill-1 px-2 text-left font-medium text-text-2 first:rounded-l-md first:pl-3 last:rounded-r-md";
const CELL = "h-14 border-b border-border-base px-2";

/** One row per column of the table, one narrow column per rule: who gets this field, without opening anything. */
export function FieldGrid({ columns, rules, pointed, onPoint, onColumn, onEditRule }: FieldGridProps) {
  const { t } = useTranslation("dataSource");
  const tint = (index: number) => (pointed === index ? "bg-fill-2" : "");
  const point = (index: number) => ({ onMouseEnter: () => onPoint(index), onMouseLeave: () => onPoint(null) });
  return (
    <section className="mt-8" aria-label={t("fields")}>
      <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-1">
        <div>
          <h4 className="text-h4 font-medium">{t("fields")}</h4>
          <p className="mt-0.5 text-body-sm text-text-3">{t("describeHint")}</p>
        </div>
        {rules.length > 0 && (
          <ul className="flex gap-4 text-caption text-text-2">
            {ACCESS.map((access) => (
              <li key={access} className="flex items-center gap-1"><AccessIcon access={access} />{t(`columnMode.${access}`)}</li>
            ))}
          </ul>
        )}
      </div>
      <div className="mt-3 overflow-x-auto">
        <table className="w-full border-separate border-spacing-0 text-body">
          <thead>
            <tr>
              <th scope="col" className={`${HEAD} sticky left-0 z-[1] w-52`}>{t("column")}</th>
              <th scope="col" className={`${HEAD} w-44 min-w-36 !pl-3`}>{t("businessName")}</th>
              <th scope="col" className={`${HEAD} min-w-52 !pl-3`}>{t("note")}</th>
              {rules.map((rule, index) => (
                <th key={rule.id ?? index} scope="col" className={`${HEAD} w-12 min-w-12 !p-0 ${tint(index)}`} {...point(index)}>
                  <button type="button" className="h-10 w-full tabular-nums hover:text-primary" title={t("editRule")}
                    aria-label={t("ruleColumn", { order: index + 1 })} onClick={() => onEditRule(index)}>
                    {index + 1}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {columns.map((item) => (
              <tr key={item.name}>
                <th scope="row" className={`${CELL} sticky left-0 z-[1] max-w-52 bg-bg-page pl-3 text-left font-normal`}>
                  <span className="flex items-center gap-1.5">
                    <span className={`truncate ${item.missing ? "text-text-3 line-through" : ""}`} title={item.name}>{item.name}</span>
                    {item.missing && <Tag size="small" color="danger">{t("missing")}</Tag>}
                    {item.is_new && <Tag size="small" color="warning">{t("newColumn")}</Tag>}
                  </span>
                  <span className="block truncate text-caption text-text-3" title={item.type}>{item.type}</span>
                </th>
                <td className={`${CELL} !pl-0`}>
                  <QuietInput label={`${item.name} ${t("businessName")}`} placeholder={t("addBusinessName")} maxLength={100}
                    value={item.label} onChange={(value) => onColumn(item.name, "label", value)} />
                </td>
                <td className={`${CELL} !pl-0`}>
                  <QuietInput label={`${item.name} ${t("note")}`} placeholder={t("addNote")} maxLength={500}
                    value={item.description} onChange={(value) => onColumn(item.name, "description", value)} />
                </td>
                {rules.map((rule, index) => {
                  const access = item.missing ? "hidden" : accessOf(rule, item.name);
                  const name = t("ruleAccess", { order: index + 1, access: t(`columnMode.${access}`) });
                  return (
                    <td key={rule.id ?? index} className={`${CELL} !p-0 ${tint(index)}`} {...point(index)}>
                      {/* The column head opens the same rule by keyboard; hundreds of tab stops would not help. */}
                      <button type="button" tabIndex={-1} className="flex h-14 w-full items-center justify-center" title={name} aria-label={name}
                        onClick={() => onEditRule(index)}>
                        <AccessIcon access={access} />
                      </button>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
