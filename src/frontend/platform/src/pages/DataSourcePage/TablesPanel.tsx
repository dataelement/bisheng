import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import { getDataTablesApi, syncDataTablesApi, updateDataTableApi, type DataTable } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { Button, Input, Modal, Pagination, SearchInput, StateView, Switch, Tag, Textarea, toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { showDataSourceError } from "./shared";

const PAGE_SIZE = 50;

export const tablesKey = (sourceId: string) => ["data-tables", sourceId];

export function TablesPanel({ sourceId, onShowRules }: { sourceId: string; onShowRules: (tableId: string) => void }) {
  const { t } = useTranslation("dataSource");
  const client = useQueryClient();
  const [keyword, setKeyword] = useState("");
  const locale = usePaginationLocale();
  const [page, setPage] = useState(1);
  const [pending, setPending] = useState<string | null>(null);
  const [editing, setEditing] = useState<DataTable | null>(null);
  const { data, isLoading, isError, refetch } = useQuery(tablesKey(sourceId), () => getDataTablesApi(sourceId));
  const word = keyword.trim().toLowerCase();
  const matches = (data ?? []).filter((item) => `${item.name} ${item.label}`.toLowerCase().includes(word));
  const rows = matches.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const replace = (table: DataTable) =>
    client.setQueryData<DataTable[]>(tablesKey(sourceId), (old) => old?.map((item) => (item.id === table.id ? table : item)));
  const run = async (key: string, action: () => Promise<void>) => {
    setPending(key);
    try {
      await action();
    } catch (error) {
      showDataSourceError(error, t);
    } finally {
      setPending(null);
    }
  };
  const handleSync = () =>
    run("sync", async () => {
      client.setQueryData(tablesKey(sourceId), await syncDataTablesApi(sourceId));
      toast.show({ type: "success", message: t("synced") });
    });

  if (isLoading) return <LoadingState size="panel" />;
  if (isError) return <StateView title={t("loadFailed")} action={<Button onClick={() => void refetch()}>{t("retry")}</Button>} />;
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3">
        <p className="min-w-0 flex-1 text-sm text-text-3">{t("tablesHint")}</p>
        <div className="w-60 shrink-0">
          <SearchInput
            placeholder={t("searchTable")}
            onChange={(event) => {
              setKeyword(event.target.value);
              setPage(1);
            }}
          />
        </div>
        <Button variant="outlined" color="default" icon={<Outlined.Refresh />} loading={pending === "sync"}
          disabled={pending !== null} onClick={() => void handleSync()}>
          {t("sync")}
        </Button>
      </div>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t("tableName")}</TableHead>
            <TableHead>{t("businessName")}</TableHead>
            <TableHead className="w-24">{t("columnCount")}</TableHead>
            <TableHead className="w-44">{t("rules")}</TableHead>
            <TableHead className="w-24">{t("open")}</TableHead>
            <TableHead className="w-28 text-right">{t("operations")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((table) => (
            <TableRow key={table.id}>
              <TableCell className="max-w-0">
                <div className="flex items-center gap-2">
                  <span className="truncate font-medium">{table.name}</span>
                  {table.missing && <Tag size="small" color="danger">{t("missing")}</Tag>}
                  {!table.missing && table.columns.some((item) => item.is_new) && (
                    <Tag size="small" color="warning">{t("hasNewColumns")}</Tag>
                  )}
                </div>
              </TableCell>
              <TableCell className="max-w-0">
                <span className="block truncate">{table.label || "--"}</span>
              </TableCell>
              <TableCell>{table.columns.filter((item) => !item.missing).length}</TableCell>
              <TableCell>
                {table.is_open ? (
                  <span className="flex items-center gap-2">
                    <button type="button" className="text-primary hover:underline" onClick={() => onShowRules(table.id)}>
                      {t("ruleCount", { count: table.rule_count })}
                    </button>
                    {table.has_broken_rule && <Tag size="small" color="danger">{t("broken")}</Tag>}
                  </span>
                ) : (
                  "--"
                )}
              </TableCell>
              <TableCell>
                <Switch
                  size="small"
                  aria-label={t("openTable", { name: table.name })}
                  checked={table.is_open}
                  loading={pending === table.id}
                  disabled={pending !== null || (table.missing && !table.is_open)}
                  onCheckedChange={(checked) =>
                    void run(table.id, async () => {
                      replace(await updateDataTableApi(sourceId, table.id, { is_open: checked }));
                    })
                  }
                />
              </TableCell>
              <TableCell className="text-right">
                <Button variant="text" size="small" onClick={() => setEditing(table)}>
                  {t("describe")}
                </Button>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {matches.length > PAGE_SIZE && (
        <Pagination locale={locale} current={page} pageSize={PAGE_SIZE} total={matches.length} showTotal
          onChange={(next) => setPage(next)} />
      )}
      {!rows.length && <StateView size="panel" title={t(word ? "noMatch" : "noTables")} />}
      {editing && (
        <DescribeDialog
          sourceId={sourceId}
          table={editing}
          onClose={() => setEditing(null)}
          onSaved={(table) => {
            replace(table);
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}

interface DescribeDialogProps {
  sourceId: string;
  table: DataTable;
  onClose: () => void;
  onSaved: (table: DataTable) => void;
}

/** Business names and notes, which are what the model reads to pick a table and a column (AC-10). */
function DescribeDialog({ sourceId, table, onClose, onSaved }: DescribeDialogProps) {
  const { t } = useTranslation("dataSource");
  const [label, setLabel] = useState(table.label);
  const [description, setDescription] = useState(table.description);
  const [columns, setColumns] = useState(table.columns);
  const [pending, setPending] = useState(false);
  const setColumn = (name: string, patch: { label?: string; description?: string }) =>
    setColumns((current) => current.map((item) => (item.name === name ? { ...item, ...patch } : item)));
  const handleSave = async () => {
    setPending(true);
    try {
      const saved = await updateDataTableApi(sourceId, table.id, {
        label,
        description,
        columns: columns.map((item) => ({ name: item.name, label: item.label, description: item.description })),
      });
      toast.show({ type: "success", message: t("saved") });
      onSaved(saved);
    } catch (error) {
      showApiError(error);
      setPending(false);
    }
  };
  return (
    <Modal
      open
      size="large"
      maskClosable={false}
      submitting={pending}
      closeLabel={t("cancel")}
      title={table.name}
      onOpenChange={(open) => !open && onClose()}
      footer={
        <>
          <Button variant="outlined" color="default" disabled={pending} onClick={onClose}>{t("cancel")}</Button>
          <Button loading={pending} onClick={() => void handleSave()}>{t("save")}</Button>
        </>
      }
    >
      <div className="space-y-4 py-1">
        <p className="text-sm text-text-3">{t("describeHint")}</p>
        <label className="block space-y-1.5 text-sm">
          <span>{t("businessName")}</span>
          <Input value={label} maxLength={100} onChange={(event) => setLabel(event.target.value)} />
        </label>
        <label className="block space-y-1.5 text-sm">
          <span>{t("note")}</span>
          <Textarea rows={2} value={description} maxLength={1000} onChange={(event) => setDescription(event.target.value)} />
        </label>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-1/4">{t("column")}</TableHead>
              <TableHead className="w-1/6">{t("columnType")}</TableHead>
              <TableHead>{t("businessName")}</TableHead>
              <TableHead>{t("note")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {columns.map((item) => (
              <TableRow key={item.name}>
                <TableCell className="max-w-0">
                  <span className="flex items-center gap-2">
                    <span className="truncate" title={item.name}>{item.name}</span>
                    {item.missing && <Tag size="small" color="danger">{t("missing")}</Tag>}
                    {item.is_new && <Tag size="small" color="warning">{t("newColumn")}</Tag>}
                  </span>
                </TableCell>
                <TableCell className="max-w-0"><span className="block truncate text-text-3">{item.type}</span></TableCell>
                <TableCell>
                  <Input size="small" aria-label={`${item.name} ${t("businessName")}`} value={item.label} maxLength={100}
                    onChange={(event) => setColumn(item.name, { label: event.target.value })} />
                </TableCell>
                <TableCell>
                  <Input size="small" aria-label={`${item.name} ${t("note")}`} value={item.description} maxLength={500}
                    onChange={(event) => setColumn(item.name, { description: event.target.value })} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </Modal>
  );
}
