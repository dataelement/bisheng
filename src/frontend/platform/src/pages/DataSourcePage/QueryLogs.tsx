import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import { getDataQueryLogsApi, type DataQueryLog } from "@/controllers/API/dataSource";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { Button, Modal, Pagination, StateView, Tag } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

const PAGE_SIZE = 20;
const STATUS_COLOR = { success: "success", rejected: "warning", failed: "danger" } as const;

export function QueryLogs({ sourceId }: { sourceId: string }) {
  const { t } = useTranslation("dataSource");
  const locale = usePaginationLocale();
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState<DataQueryLog | null>(null);
  const { data, isLoading, isError, refetch } = useQuery(
    ["data-query-logs", sourceId, page],
    () => getDataQueryLogsApi(sourceId, page, PAGE_SIZE),
    { keepPreviousData: true },
  );
  const asker = (log: DataQueryLog) => log.asker_name || t(`asker.${log.asker_type}`);
  const app = (log: DataQueryLog) => log.app_name || t(`appType.${log.app_type}`, { defaultValue: "--" });

  if (isLoading) return <LoadingState size="panel" />;
  if (isError) return <StateView title={t("loadFailed")} action={<Button onClick={() => void refetch()}>{t("retry")}</Button>} />;
  if (!data?.total) return <StateView className="pt-16" title={t("noLogs")} description={t("noLogsHint")} />;
  const facts: [string, ReactNode][] = detail
    ? [
        [t("time"), detail.create_time.replace("T", " ")],
        [t("askedBy"), asker(detail)],
        [t("queriedAs"), detail.effective_user_name || "--"],
        [t("usedIn"), app(detail)],
        [t("usedRules"), detail.rules.map((rule) => `${rule.table}: ${rule.name || t("unnamedRule")}`).join("; ") || "--"],
        [t("rowCount"), detail.row_count],
        [t("duration"), detail.duration_ms],
        [t("reason"), detail.reason || "--"],
      ]
    : [];
  return (
    <div className="space-y-3">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-44">{t("time")}</TableHead>
            <TableHead className="w-32">{t("askedBy")}</TableHead>
            <TableHead className="w-32">{t("queriedAs")}</TableHead>
            <TableHead className="w-40">{t("usedIn")}</TableHead>
            <TableHead>{t("sql")}</TableHead>
            <TableHead className="w-20 text-right">{t("rowCount")}</TableHead>
            <TableHead className="w-28 text-right">{t("duration")}</TableHead>
            <TableHead className="w-24">{t("result")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.data.map((log) => (
            <TableRow key={log.id}>
              <TableCell className="whitespace-nowrap">{log.create_time.replace("T", " ").slice(0, 19)}</TableCell>
              <TableCell className="max-w-0"><span className="block truncate">{asker(log)}</span></TableCell>
              <TableCell className="max-w-0"><span className="block truncate">{log.effective_user_name || "--"}</span></TableCell>
              <TableCell className="max-w-0"><span className="block truncate">{app(log)}</span></TableCell>
              <TableCell className="max-w-0">
                <button type="button" className="block w-full truncate text-left font-mono text-xs hover:text-primary"
                  onClick={() => setDetail(log)}>
                  {log.sql_text}
                </button>
              </TableCell>
              <TableCell className="text-right tabular-nums">{log.row_count}</TableCell>
              <TableCell className="text-right tabular-nums">{log.duration_ms}</TableCell>
              <TableCell><Tag color={STATUS_COLOR[log.status]}>{t(`logStatus.${log.status}`)}</Tag></TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      <Pagination locale={locale} current={page} pageSize={PAGE_SIZE} total={data.total} showTotal onChange={(next) => setPage(next)} />
      {detail && (
        <Modal open title={t("logDetail")} closeLabel={t("close")} onOpenChange={(open) => !open && setDetail(null)}>
          <dl className="grid grid-cols-[120px_1fr] gap-y-2 py-1 text-sm">
            {facts.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-text-3">{name}</dt>
                <dd className="break-words">{value}</dd>
              </div>
            ))}
          </dl>
          <pre className="mt-3 whitespace-pre-wrap break-words rounded-md bg-fill-1 p-3 text-xs">{detail.sql_text}</pre>
        </Modal>
      )}
    </div>
  );
}
