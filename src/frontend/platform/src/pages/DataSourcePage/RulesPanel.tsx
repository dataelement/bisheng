import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import { getDataRulesApi, getDataTablesApi, saveDataRulesApi, type DataRule } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { Alert, Button, Select, StateView, Tag, toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { PreviewDialog } from "./PreviewDialog";
import { RuleDialog } from "./RuleDialog";
import { accessOf, emptyRule, moved } from "./ruleModel";
import { offerUseGrant } from "./offerUseGrant";
import { tableLabel } from "./shared";
import { tablesKey } from "./TablesPanel";
import { useRuleText } from "./useRuleText";

interface RulesPanelProps {
  sourceId: string;
  tableId: string | null;
  onTableChange: (tableId: string) => void;
}

export function RulesPanel({ sourceId, tableId, onTableChange }: RulesPanelProps) {
  const { t } = useTranslation("dataSource");
  const labels = useSelectLabels();
  const client = useQueryClient();
  const text = useRuleText();
  const [editing, setEditing] = useState<{ rule: DataRule; index: number } | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [saving, setSaving] = useState(false);
  const tables = useQuery(tablesKey(sourceId), () => getDataTablesApi(sourceId));
  const open = (tables.data ?? []).filter((item) => item.is_open);
  const table = open.find((item) => item.id === tableId) ?? open[0];
  const rulesKey = ["data-rules", sourceId, table?.id];
  const rules = useQuery(rulesKey, () => getDataRulesApi(sourceId, table!.id), { enabled: !!table });

  if (tables.isLoading) return <LoadingState size="panel" />;
  if (tables.isError) {
    return <StateView title={t("loadFailed")} action={<Button onClick={() => void tables.refetch()}>{t("retry")}</Button>} />;
  }
  if (!table) return <StateView className="pt-16" title={t("noOpenTables")} description={t("noOpenTablesHint")} />;

  const list = rules.data ?? [];
  const save = async (next: DataRule[]) => {
    setSaving(true);
    try {
      const saved = await saveDataRulesApi(sourceId, table.id, next);
      client.setQueryData(rulesKey, saved);
      void client.invalidateQueries(tablesKey(sourceId));
      toast.show({ type: "success", message: t("saved") });
      return true;
    } catch (error) {
      showApiError(error);
      return false;
    } finally {
      setSaving(false);
    }
  };
  const handleSubmit = async (rule: DataRule) => {
    if (!editing) return;
    const next = [...list];
    next.splice(editing.index, 1, rule);
    if (!(await save(next))) return;
    setEditing(null);
    void offerUseGrant(sourceId, rule.body.subjects, t);
  };
  const handleDelete = (index: number) =>
    bsConfirm({
      title: t("deleteRuleTitle"),
      desc: t("deleteRuleDesc"),
      okTxt: t("delete"),
      onOk: (next) => save(list.filter((_, position) => position !== index)).then((done) => done && next()),
    });

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <div className="w-80">
          <Select {...labels} showSearch aria-label={t("tableName")} value={table.id}
            options={open.map((item) => ({ value: item.id, label: tableLabel(item) }))}
            onChange={(value) => value && onTableChange(String(value))} />
        </div>
        <Button className="ml-auto" variant="outlined" color="default" onClick={() => setPreviewing(true)}>{t("preview")}</Button>
        <Button disabled={!rules.data || saving} onClick={() => setEditing({ rule: emptyRule(table), index: list.length })}>
          {t("addRule")}
        </Button>
      </div>
      <Alert type="info" description={t("rulesHint")} />
      {rules.isLoading && <LoadingState size="panel" />}
      {rules.isError && (
        <StateView size="panel" title={t("loadFailed")} action={<Button onClick={() => void rules.refetch()}>{t("retry")}</Button>} />
      )}
      {rules.data && !list.length && <StateView size="panel" title={t("noRules")} description={t("noRulesHint")} />}
      {list.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-16">{t("order")}</TableHead>
              <TableHead className="w-1/6">{t("ruleName")}</TableHead>
              <TableHead className="w-1/4">{t("subjects")}</TableHead>
              <TableHead>{t("rowRange")}</TableHead>
              <TableHead className="w-1/5">{t("columnAccess")}</TableHead>
              <TableHead className="w-40 text-right">{t("operations")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {list.map((rule, index) => {
              const present = table.columns.filter((item) => !item.missing);
              const count = (kind: string) => present.filter((item) => accessOf(rule, item.name) === kind).length;
              const subjects = rule.body.subjects.map(text.subject).join(", ");
              const rows = text.rows(rule);
              return (
                <TableRow key={rule.id ?? index}>
                  <TableCell>{index + 1}</TableCell>
                  <TableCell className="max-w-0">
                    <span className="flex items-center gap-2">
                      <span className="truncate" title={rule.name}>{rule.name || t("unnamedRule")}</span>
                      {rule.broken && <Tag size="small" color="danger">{t("broken")}</Tag>}
                    </span>
                  </TableCell>
                  <TableCell className="max-w-0"><span className="block truncate" title={subjects}>{subjects}</span></TableCell>
                  <TableCell className="max-w-0"><span className="block truncate" title={rows}>{rows}</span></TableCell>
                  <TableCell className="text-text-2">
                    {t("accessCount", { visible: count("visible"), masked: count("masked"), hidden: count("hidden") })}
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-1">
                      <Button variant="text" color="default" size="small" iconOnly aria-label={t("moveUp")}
                        disabled={saving || index === 0} onClick={() => void save(moved(list, index, index - 1))}>
                        <Outlined.ArrowUp />
                      </Button>
                      <Button variant="text" color="default" size="small" iconOnly aria-label={t("moveDown")}
                        disabled={saving || index === list.length - 1} onClick={() => void save(moved(list, index, index + 1))}>
                        <Outlined.ArrowDown />
                      </Button>
                      <Button variant="text" color="default" size="small" iconOnly aria-label={t("edit")}
                        disabled={saving} onClick={() => setEditing({ rule, index })}>
                        <Outlined.Edit />
                      </Button>
                      <Button variant="text" color="default" size="small" iconOnly aria-label={t("delete")}
                        disabled={saving} onClick={() => handleDelete(index)}>
                        <Outlined.Delete />
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
      {editing && (
        <RuleDialog sourceId={sourceId} table={table} rule={editing.rule} saving={saving} onClose={() => setEditing(null)}
          onSubmit={(rule) => void handleSubmit(rule)} />
      )}
      {previewing && (
        <PreviewDialog sourceId={sourceId} table={table} rules={list} onClose={() => setPreviewing(false)} />
      )}
    </div>
  );
}
