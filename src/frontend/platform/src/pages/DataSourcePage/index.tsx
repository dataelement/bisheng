import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import { userContext } from "@/contexts/userContext";
import { getDataSourcesApi, type DataSource } from "@/controllers/API/dataSource";
import { Button, EmptyStateIllustration, SearchInput, StateView, Tag } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { Database } from "lucide-react";
import { useContext, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import { ConnectionDialog } from "./ConnectionDialog";
import { DataSourceDetail } from "./DataSourceDetail";
import { DB_TYPE_NAMES } from "./shared";

/** The list, or one data source when the address names it. */
export function DataSourcePage() {
  const [params, setParams] = useSearchParams();
  const sourceId = params.get("source");
  const handleOpen = (id: string | null) => setParams(id ? { view: "source", source: id } : { view: "source" });
  return sourceId ? (
    <DataSourceDetail key={sourceId} sourceId={sourceId} onBack={() => handleOpen(null)} />
  ) : (
    <DataSourceList onOpen={handleOpen} />
  );
}

function DataSourceList({ onOpen }: { onOpen: (id: string) => void }) {
  const { t } = useTranslation("dataSource");
  const { user } = useContext(userContext);
  const [keyword, setKeyword] = useState("");
  const [creating, setCreating] = useState(false);
  const { data, isLoading, isError, refetch } = useQuery(["data-sources"], getDataSourcesApi);
  const canCreate = user?.role === "admin" || (user?.web_menu || []).includes("create_data_source");
  const word = keyword.trim().toLowerCase();
  const rows = (data ?? []).filter((item) => `${item.name} ${item.description}`.toLowerCase().includes(word));

  if (isLoading) return <LoadingState size="page" className="h-full" />;
  if (isError) {
    return (
      <StateView title={t("loadFailed")} action={<Button onClick={() => void refetch()}>{t("retry")}</Button>} />
    );
  }
  return (
    <div className="flex h-full flex-col px-4 pt-4">
      <div className="flex shrink-0 items-center justify-end gap-4">
        <div className="w-60">
          <SearchInput placeholder={t("searchName")} onChange={(event) => setKeyword(event.target.value)} />
        </div>
        {canCreate && <Button onClick={() => setCreating(true)}>{t("create")}</Button>}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto pb-20">
        {rows.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("name")}</TableHead>
                <TableHead className="w-40">{t("dbType")}</TableHead>
                <TableHead className="w-32">{t("status")}</TableHead>
                <TableHead className="w-32">{t("access")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((item) => (
                <SourceRow key={item.id} source={item} onOpen={onOpen} />
              ))}
            </TableBody>
          </Table>
        ) : (
          <StateView
            className="pt-24"
            image={<EmptyStateIllustration />}
            title={word ? t("noMatch") : t("empty")}
            description={word ? undefined : t(canCreate ? "emptyCreateHint" : "emptyAskHint")}
          />
        )}
      </div>
      {creating && (
        <ConnectionDialog
          onClose={() => setCreating(false)}
          onSaved={(source) => {
            setCreating(false);
            onOpen(source.id);
          }}
        />
      )}
    </div>
  );
}

function SourceRow({ source, onOpen }: { source: DataSource; onOpen: (id: string) => void }) {
  const { t } = useTranslation("dataSource");
  const name = <span className="block truncate font-medium">{source.name}</span>;
  return (
    <TableRow>
      <TableCell className="max-w-0">
        <div className="flex items-center gap-2">
          <Database size={16} className="shrink-0 text-text-2" aria-hidden />
          <div className="min-w-0">
            {source.can_manage ? (
              <button type="button" className="block max-w-full text-left hover:text-primary" onClick={() => onOpen(source.id)}>
                {name}
              </button>
            ) : (
              name
            )}
            <span className="block truncate text-xs text-text-3">{source.description}</span>
          </div>
        </div>
      </TableCell>
      <TableCell>{DB_TYPE_NAMES[source.db_type]}</TableCell>
      <TableCell>
        <Tag dot color={source.enabled ? "success" : "default"}>{t(source.enabled ? "enabled" : "disabled")}</Tag>
      </TableCell>
      <TableCell>{t(source.can_manage ? "canManage" : "canUse")}</TableCell>
    </TableRow>
  );
}
