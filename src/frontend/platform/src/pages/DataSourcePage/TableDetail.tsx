import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { getDataRulesApi, saveDataRulesApi, updateDataTableApi, type DataRule, type DataTable } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { Button, Switch, Tag, toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { FieldGrid } from "./FieldGrid";
import { offerUseGrant } from "./offerUseGrant";
import { PreviewDialog } from "./PreviewDialog";
import { QuietInput } from "./QuietInput";
import { RuleDialog } from "./RuleDialog";
import { RuleList } from "./RuleList";
import { emptyRule } from "./ruleModel";
import { tablesKey } from "./shared";
import { useLeaveGuard } from "./useLeaveGuard";
import { useTableDraft } from "./useTableDraft";

interface TableDetailProps {
  sourceId: string;
  table: DataTable;
  onChanged: (table: DataTable) => void;
}

/** Everything about one table on one page: what it means, who sees which rows, and which columns they get. */
export function TableDetail({ sourceId, table, onChanged }: TableDetailProps) {
  const { t } = useTranslation("dataSource");
  const id = useId();
  const client = useQueryClient();
  const draft = useTableDraft(table);
  useLeaveGuard(draft.changes);
  const [pending, setPending] = useState<"open" | "texts" | "rules" | null>(null);
  const [editing, setEditing] = useState<{ rule: DataRule; index: number } | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [pointed, setPointed] = useState<number | null>(null);
  const rulesKey = ["data-rules", sourceId, table.id];
  const rules = useQuery(rulesKey, () => getDataRulesApi(sourceId, table.id), { enabled: table.is_open });
  const list = (table.is_open && rules.data) || [];

  const handleOpen = async (open: boolean) => {
    setPending("open");
    try {
      onChanged(await updateDataTableApi(sourceId, table.id, { is_open: open }));
      // The first opening writes a rule for the creator (AC-21).
      await client.invalidateQueries(rulesKey);
    } catch (error) {
      showApiError(error);
    } finally {
      setPending(null);
    }
  };
  const handleSaveTexts = async () => {
    setPending("texts");
    try {
      onChanged(await updateDataTableApi(sourceId, table.id, draft.form));
      draft.reset();
      toast.show({ type: "success", message: t("saved") });
    } catch (error) {
      showApiError(error);
    } finally {
      setPending(null);
    }
  };
  const saveRules = async (next: DataRule[]) => {
    setPending("rules");
    // A dragged row stays where it was dropped while the request is on its way.
    client.setQueryData(rulesKey, next);
    try {
      client.setQueryData(rulesKey, await saveDataRulesApi(sourceId, table.id, next));
      void client.invalidateQueries(tablesKey(sourceId));
      toast.show({ type: "success", message: t("saved") });
      return true;
    } catch (error) {
      client.setQueryData(rulesKey, list);
      showApiError(error);
      return false;
    } finally {
      setPending(null);
    }
  };
  const handleSubmitRule = async (rule: DataRule) => {
    if (!editing) return;
    const next = [...list];
    next.splice(editing.index, 1, rule);
    if (!(await saveRules(next))) return;
    setEditing(null);
    void offerUseGrant(sourceId, rule.body.subjects, t);
  };
  const handleDeleteRule = (index: number) =>
    bsConfirm({
      title: t("deleteRuleTitle"),
      desc: t("deleteRuleDesc"),
      okTxt: t("delete"),
      onOk: (next) => saveRules(list.filter((_, position) => position !== index)).then((done) => done && next()),
    });
  const handleEditRule = (index: number) => setEditing({ rule: list[index], index });

  return (
    <section aria-label={table.name} className="flex min-h-0 min-w-0 flex-1 flex-col lg:pl-6">
      <div className="min-h-0 flex-1 overflow-y-auto pb-8 pr-1">
        <header className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <h3 className="min-w-0 break-all text-h3 font-medium">{table.name}</h3>
          {table.missing && <Tag color="danger">{t("missing")}</Tag>}
          <div className="ml-auto flex shrink-0 items-center gap-4">
            {table.is_open && (
              <Button variant="outlined" color="default" onClick={() => setPreviewing(true)}>{t("preview")}</Button>
            )}
            <label className="flex items-center gap-2 text-body text-text-2">
              {t("open")}
              <Switch aria-label={t("openTable", { name: table.name })} checked={table.is_open} loading={pending === "open"}
                disabled={pending !== null || (table.missing && !table.is_open)} onCheckedChange={(open) => void handleOpen(open)} />
            </label>
          </div>
        </header>
        <div className="-ml-3 mt-2 grid gap-x-2 sm:grid-cols-[minmax(160px,240px)_1fr]">
          <QuietInput id={`${id}-label`} label={t("businessName")} placeholder={t("addBusinessName")} maxLength={100}
            value={draft.label} onChange={(value) => draft.setText("label", value)} />
          <QuietInput id={`${id}-note`} label={t("note")} placeholder={t("addTableNote")} maxLength={1000}
            value={draft.description} onChange={(value) => draft.setText("description", value)} />
        </div>

        {table.is_open ? (
          <RuleList table={table} rules={list} loading={rules.isLoading} failed={rules.isError} busy={pending === "rules"}
            pointed={pointed} onPoint={setPointed} onRetry={() => void rules.refetch()}
            onAdd={() => setEditing({ rule: emptyRule(table), index: list.length })}
            onEdit={handleEditRule} onDelete={handleDeleteRule} onReorder={(next) => void saveRules(next)} />
        ) : (
          <div className="mt-6 flex flex-wrap items-center gap-4 rounded-lg bg-fill-1 px-4 py-4">
            <div className="min-w-0 flex-1 basis-80">
              <p className="text-h4 font-medium">{t(table.missing ? "missingTitle" : "closedTitle")}</p>
              <p className="mt-0.5 text-body-sm text-text-3">{t(table.missing ? "missingHint" : "closedHint")}</p>
            </div>
            {!table.missing && (
              <Button loading={pending === "open"} disabled={pending !== null} onClick={() => void handleOpen(true)}>{t("openThis")}</Button>
            )}
          </div>
        )}
        <FieldGrid columns={draft.columns} rules={list} pointed={pointed} onPoint={setPointed}
          onColumn={draft.setColumn} onEditRule={handleEditRule} />
      </div>
      {draft.changes > 0 && (
        <div role="region" aria-label={t("unsaved", { count: draft.changes })}
          className="flex shrink-0 items-center gap-2 border-t border-border-base py-3">
          <span className="mr-auto text-body text-text-2" aria-live="polite">{t("unsaved", { count: draft.changes })}</span>
          <Button variant="outlined" color="default" disabled={pending === "texts"} onClick={draft.reset}>{t("discard")}</Button>
          <Button loading={pending === "texts"} disabled={pending !== null} onClick={() => void handleSaveTexts()}>{t("save")}</Button>
        </div>
      )}
      {editing && (
        <RuleDialog sourceId={sourceId} table={table} rule={editing.rule} saving={pending === "rules"}
          onClose={() => setEditing(null)} onSubmit={(rule) => void handleSubmitRule(rule)} />
      )}
      {previewing && <PreviewDialog sourceId={sourceId} table={table} rules={list} onClose={() => setPreviewing(false)} />}
    </section>
  );
}
