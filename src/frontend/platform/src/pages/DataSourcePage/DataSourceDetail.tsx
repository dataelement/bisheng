import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import {
  deleteDataSourceApi,
  getDataSourceApi,
  getDataSourceUsageApi,
  setDataSourceStatusApi,
  type DataSource,
} from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { Button, Dropdown, DropdownItem, DropdownSeparator, StateView, Tabs, Tag, toast } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ConnectionDialog } from "./ConnectionDialog";
import { QueryLogs } from "./QueryLogs";
import { RulesPanel } from "./RulesPanel";
import { DB_TYPE_NAMES } from "./shared";
import { TablesPanel } from "./TablesPanel";

export function DataSourceDetail({ sourceId, onBack }: { sourceId: string; onBack: () => void }) {
  const { t } = useTranslation("dataSource");
  const [tab, setTab] = useState("tables");
  const [ruleTable, setRuleTable] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [granting, setGranting] = useState(false);
  const { data: source, isLoading, refetch } = useQuery(["data-source", sourceId], () => getDataSourceApi(sourceId));

  const handleStatus = (current: DataSource) => {
    const apply = async () => {
      try {
        await setDataSourceStatusApi(current.id, !current.enabled);
        await refetch();
      } catch (error) {
        showApiError(error);
      }
    };
    if (!current.enabled) return void apply();
    bsConfirm({
      variant: "default",
      title: t("disableTitle"),
      desc: t("disableDesc"),
      okTxt: t("disable"),
      onOk: (next) => apply().then(next),
    });
  };
  const handleDelete = async (current: DataSource) => {
    try {
      const { total } = await getDataSourceUsageApi(current.id);
      bsConfirm({
        title: t("deleteTitle", { name: current.name }),
        desc: total ? t("deleteUsed", { total }) : t("deleteUnused"),
        okTxt: t("delete"),
        onOk: (next) =>
          deleteDataSourceApi(current.id).then(() => {
            next();
            toast.show({ type: "success", message: t("deleted") });
            onBack();
          }),
      });
    } catch (error) {
      showApiError(error);
    }
  };

  if (isLoading) return <LoadingState size="page" className="h-full" />;
  if (!source?.can_manage) {
    return <StateView className="pt-24" title={t("notManageable")} action={<Button onClick={onBack}>{t("back")}</Button>} />;
  }
  return (
    <div className="flex h-full flex-col px-4 pt-4">
      <div className="flex shrink-0 items-center gap-2 pb-2">
        <Button variant="text" color="default" iconOnly aria-label={t("back")} onClick={onBack}>
          <Outlined.ArrowLeft />
        </Button>
        <h2 className="min-w-0 truncate text-h4">{source.name}</h2>
        <Tag>{DB_TYPE_NAMES[source.db_type]}</Tag>
        {!source.enabled && <Tag color="warning">{t("disabled")}</Tag>}
        <div className="ml-auto flex shrink-0 items-center gap-2">
          <Button variant="outlined" color="default" onClick={() => setEditing(true)}>
            {t("editConnection")}
          </Button>
          <Button variant="outlined" color="default" onClick={() => setGranting(true)}>
            {t("grants")}
          </Button>
          <Dropdown
            align="end"
            menu={
              <>
                <DropdownItem onSelect={() => handleStatus(source)}>{t(source.enabled ? "disable" : "enable")}</DropdownItem>
                {source.can_delete && (
                  <>
                    <DropdownSeparator />
                    <DropdownItem danger icon={<Outlined.Delete />} onSelect={() => void handleDelete(source)}>
                      {t("delete")}
                    </DropdownItem>
                  </>
                )}
              </>
            }
          >
            <Button variant="outlined" color="default" iconOnly aria-label={t("more")}>
              <Outlined.More />
            </Button>
          </Dropdown>
        </div>
      </div>
      <Tabs
        aria-label={source.name}
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "tables", label: t("tables") },
          { key: "rules", label: t("rules") },
          { key: "logs", label: t("logs") },
        ]}
      />
      <div className="min-h-0 flex-1 overflow-y-auto pb-10 pt-4">
        {tab === "tables" && (
          <TablesPanel
            sourceId={source.id}
            onShowRules={(tableId) => {
              setRuleTable(tableId);
              setTab("rules");
            }}
          />
        )}
        {tab === "rules" && <RulesPanel sourceId={source.id} tableId={ruleTable} onTableChange={setRuleTable} />}
        {tab === "logs" && <QueryLogs sourceId={source.id} />}
      </div>
      {editing && (
        <ConnectionDialog
          source={source}
          onClose={() => setEditing(false)}
          onSaved={() => {
            setEditing(false);
            void refetch();
          }}
        />
      )}
      <PermissionDialog
        open={granting}
        onOpenChange={setGranting}
        resourceType="data_source"
        resourceId={source.id}
        resourceName={source.name}
      />
    </div>
  );
}
