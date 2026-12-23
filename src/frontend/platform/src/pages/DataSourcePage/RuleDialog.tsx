import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import type { ColumnAccess, DataRule, DataTable, RuleCondition } from "@/controllers/API/dataSource";
import { Alert, Button, Checkbox, Input, Modal, Radio, RadioGroup, Segmented, Tag } from "@bisheng/ui";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { ConditionRow } from "./ConditionRow";
import { accessOf, isRuleValid } from "./ruleModel";
import { SubjectPicker } from "./SubjectPicker";
import { useRuleText } from "./useRuleText";

const ACCESS: ColumnAccess[] = ["visible", "masked", "hidden"];

interface RuleDialogProps {
  sourceId: string;
  table: DataTable;
  rule: DataRule;
  saving: boolean;
  onClose: () => void;
  onSubmit: (rule: DataRule) => void;
}

export function RuleDialog({ sourceId, table, rule, saving, onClose, onSubmit }: RuleDialogProps) {
  const { t } = useTranslation("dataSource");
  const id = useId();
  const text = useRuleText();
  const [draft, setDraft] = useState(rule);
  const [picking, setPicking] = useState(false);
  const { body } = draft;
  const everyone = body.subjects.some((item) => item.type === "everyone");
  const columns = table.columns.filter((item) => !item.missing);
  const usable = columns.filter((item) => item.kind !== "other");
  const setBody = (patch: Partial<DataRule["body"]>) =>
    setDraft((current) => ({ ...current, body: { ...current.body, ...patch } }));
  const setCondition = (index: number, next: RuleCondition | null) =>
    setBody({ conditions: body.conditions.flatMap((item, position) => (position !== index ? [item] : next ? [next] : [])) });
  const addCondition = () =>
    setBody({
      conditions: [...body.conditions, { column: usable[0]?.name ?? "", operator: "eq", values: [], attribute: null }],
    });
  const accessOptions = ACCESS.map((value) => ({ value, label: t(`columnMode.${value}`) }));

  return (
    <Modal
      open
      size="large"
      maskClosable={false}
      submitting={saving}
      closeLabel={t("cancel")}
      title={t(rule.id ? "editRule" : "addRule")}
      onOpenChange={(open) => !open && onClose()}
      footer={
        <>
          <Button variant="outlined" color="default" disabled={saving} onClick={onClose}>{t("cancel")}</Button>
          <Button loading={saving} disabled={!isRuleValid(draft, table)} onClick={() => onSubmit(draft)}>{t("save")}</Button>
        </>
      }
    >
      <div className="space-y-6 py-1 text-sm">
        <div className="space-y-1.5">
          <label htmlFor={`${id}-name`}>{t("ruleName")}</label>
          <Input id={`${id}-name`} value={draft.name} maxLength={100} placeholder={t("ruleNameHint")}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
        </div>

        <section className="space-y-2">
          <h3 className="font-medium">{t("subjects")}</h3>
          <Checkbox label={t("subject.everyone")} checked={everyone}
            onCheckedChange={(checked) =>
              setBody({ subjects: checked ? [{ type: "everyone", id: null, include_children: false }] : [] })
            } />
          {!everyone && (
            <div className="flex flex-wrap items-center gap-2">
              {body.subjects.map((item) => (
                <Tag key={`${item.type}-${item.id}`} closable closeLabel={t("remove")}
                  onClose={() => setBody({ subjects: body.subjects.filter((other) => other !== item) })}>
                  {text.subject(item)}
                </Tag>
              ))}
              <Button variant="outlined" color="default" size="small" onClick={() => setPicking(true)}>
                {t("chooseSubjects")}
              </Button>
            </div>
          )}
        </section>

        <section className="space-y-2">
          <h3 className="font-medium">{t("rowRange")}</h3>
          <RadioGroup value={body.all_rows ? "all" : "some"}
            onValueChange={(value) => {
              if (value === "all") setBody({ all_rows: true, conditions: [] });
              else {
                setBody({ all_rows: false });
                addCondition();
              }
            }}>
            <Radio value="all">{t("allRows")}</Radio>
            <Radio value="some" disabled={!usable.length}>{t("someRows")}</Radio>
          </RadioGroup>
          {!body.all_rows && (
            <div className="space-y-2">
              <Segmented size="small" aria-label={t("match")} value={body.match}
                onChange={(value) => setBody({ match: value as "all" | "any" })}
                options={[{ value: "all", label: t("matchAll") }, { value: "any", label: t("matchAny") }]} />
              {body.conditions.map((condition, index) => (
                <ConditionRow key={index} table={table} condition={condition} onChange={(next) => setCondition(index, next)} />
              ))}
              <Button variant="text" size="small" onClick={addCondition}>{t("addCondition")}</Button>
              {body.conditions.some((item) => item.attribute) && <p className="text-xs text-text-3">{t("attributeHint")}</p>}
            </div>
          )}
        </section>

        <section className="space-y-2">
          <div className="flex items-center gap-2">
            <h3 className="mr-auto font-medium">{t("columnAccess")}</h3>
            <span className="text-text-3">{t("setAll")}</span>
            {accessOptions.map(({ value, label }) => (
              <Button key={value} variant="text" size="small"
                onClick={() => setBody({ columns: Object.fromEntries(columns.map((item) => [item.name, value])) })}>
                {label}
              </Button>
            ))}
          </div>
          {columns.some((item) => accessOf(draft, item.name) === "masked") && <Alert type="info" description={t("maskHint")} />}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("column")}</TableHead>
                <TableHead>{t("businessName")}</TableHead>
                <TableHead className="w-64">{t("access")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {columns.map((item) => (
                <TableRow key={item.name}>
                  <TableCell className="max-w-0">
                    <span className="flex items-center gap-2">
                      <span className="truncate" title={item.name}>{item.name}</span>
                      {item.is_new && <Tag size="small" color="warning">{t("newColumn")}</Tag>}
                    </span>
                  </TableCell>
                  <TableCell className="max-w-0"><span className="block truncate">{item.label || "--"}</span></TableCell>
                  <TableCell>
                    <Segmented size="small" aria-label={`${item.name} ${t("access")}`} value={accessOf(draft, item.name)}
                      options={accessOptions}
                      onChange={(value) => setBody({ columns: { ...body.columns, [item.name]: value as ColumnAccess } })} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      </div>
      {picking && (
        <SubjectPicker sourceId={sourceId} value={body.subjects} onClose={() => setPicking(false)}
          onAdd={(subjects) => {
            setBody({ subjects: [...body.subjects, ...subjects] });
            setPicking(false);
          }} />
      )}
    </Modal>
  );
}
