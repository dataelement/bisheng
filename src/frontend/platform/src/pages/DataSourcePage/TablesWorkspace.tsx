import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { getDataTablesApi, syncDataTablesApi, type DataTable } from "@/controllers/API/dataSource";
import { Button, Select, StateView, toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { showDataSourceError, tableLabel, tablesKey } from "./shared";
import { TableDetail } from "./TableDetail";
import { TableList } from "./TableList";

interface TablesWorkspaceProps {
  sourceId: string;
  tableId: string | null;
  onSelect: (tableId: string) => void;
}

/** Pick a table on the left; what it is, who sees it and which columns they get are on the right. */
export function TablesWorkspace({ sourceId, tableId, onSelect }: TablesWorkspaceProps) {
  const { t } = useTranslation("dataSource");
  const labels = useSelectLabels();
  const client = useQueryClient();
  const [syncing, setSyncing] = useState(false);
  const { data, isLoading, isError, refetch } = useQuery(tablesKey(sourceId), () => getDataTablesApi(sourceId));

  const handleSync = async () => {
    setSyncing(true);
    try {
      client.setQueryData(tablesKey(sourceId), await syncDataTablesApi(sourceId));
      toast.show({ type: "success", message: t("synced") });
    } catch (error) {
      showDataSourceError(error, t);
    } finally {
      setSyncing(false);
    }
  };
  const handleChanged = (table: DataTable) =>
    client.setQueryData<DataTable[]>(tablesKey(sourceId), (old) => old?.map((item) => (item.id === table.id ? table : item)));

  if (isLoading) return <LoadingState size="panel" />;
  if (isError) return <StateView title={t("loadFailed")} action={<Button onClick={() => void refetch()}>{t("retry")}</Button>} />;
  if (!data?.length) {
    return (
      <StateView className="pt-16" title={t("noTablesTitle")} description={t("noTables")}
        action={<Button loading={syncing} onClick={() => void handleSync()}>{t("sync")}</Button>} />
    );
  }
  const tables = [...data].sort((left, right) => Number(right.is_open) - Number(left.is_open));
  const table = tables.find((item) => item.id === tableId) ?? tables[0];
  return (
    <div className="flex h-full min-h-0 flex-col lg:flex-row">
      <div className="flex shrink-0 gap-2 pb-3 lg:hidden">
        <Select {...labels} showSearch className="min-w-0 flex-1" aria-label={t("tables")} value={table.id}
          options={tables.map((item) => ({ value: item.id, label: tableLabel(item), group: t(item.is_open ? "opened" : "notOpened") }))}
          onChange={(value) => value && onSelect(String(value))} />
        <Button variant="outlined" color="default" loading={syncing} onClick={() => void handleSync()}>{t("sync")}</Button>
      </div>
      <TableList tables={tables} currentId={table.id} syncing={syncing} onSelect={onSelect} onSync={() => void handleSync()} />
      <TableDetail key={table.id} sourceId={sourceId} table={table} onChanged={handleChanged} />
    </div>
  );
}
