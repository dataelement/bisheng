import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import {
  getDataQueryAskersApi,
  getDataQueryLogsApi,
  type DataQueryAsker,
  type DataQueryLog,
  type DataQueryLogFilter,
} from "@/controllers/API/dataSource";
import { useDatePickerLocale } from "@/hooks/useDatePickerLocale";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { copyText } from "@/utils";
import { Button, DatePicker, Modal, Pagination, Select, StateView, Tag, toast, type DatePickerOpenRange } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

const PAGE_SIZE = 20;
const STATUS_COLOR = { success: "success", rejected: "warning", failed: "danger" } as const;
const STATUSES = Object.keys(STATUS_COLOR) as DataQueryLog["status"][];

const askerKey = (asker: DataQueryAsker) => `${asker.type}:${asker.id ?? ""}`;

export function QueryLogs({ sourceId }: { sourceId: string }) {
  const { t } = useTranslation("dataSource");
  const labels = useSelectLabels();
  const locale = usePaginationLocale();
  const dateLocale = useDatePickerLocale();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState<DataQueryLog["status"] | null>(null);
  const [asker, setAsker] = useState<string | null>(null);
  const [range, setRange] = useState<DatePickerOpenRange | null>(null);
  const [detail, setDetail] = useState<DataQueryLog | null>(null);
  const askers = useQuery(["data-query-askers", sourceId], () => getDataQueryAskersApi(sourceId));
  const chosen = askers.data?.find((item) => askerKey(item) === asker);
  const filter: DataQueryLogFilter = {
    ...(status && { status }),
    ...(chosen && { asker_type: chosen.type, ...(chosen.id !== null && { asker_id: chosen.id }) }),
    ...(range?.[0] && { start_time: `${range[0]}T00:00:00` }),
    ...(range?.[1] && { end_time: `${range[1]}T23:59:59` }),
  };
  const filtered = Object.keys(filter).length > 0;
  const { data, isLoading, isError, refetch } = useQuery(
    ["data-query-logs", sourceId, page, filter],
    () => getDataQueryLogsApi(sourceId, page, PAGE_SIZE, filter),
    { keepPreviousData: true },
  );
  // A changed filter starts from its first page.
  const change = <T,>(set: (value: T) => void) => (value: T) => {
    set(value);
    setPage(1);
  };
  const handleClear = () => {
    setStatus(null);
    setAsker(null);
    change(setRange)(null);
  };

  const askedBy = (log: DataQueryLog) => log.asker_name || t(`asker.${log.asker_type}`);
  const as = (log: DataQueryLog) =>
    log.effective_user_name && log.effective_user_name !== log.asker_name ? t("asSomeone", { name: log.effective_user_name }) : "";
  const app = (log: DataQueryLog) => log.app_name || t(`appType.${log.app_type}`, { defaultValue: "—" });
  const reason = (log: DataQueryLog) => log.reason && t(`queryReason.${log.reason}`, { defaultValue: log.reason });
  const duration = (ms: number) => (ms < 1000 ? t("milliseconds", { count: ms }) : t("seconds", { value: (ms / 1000).toFixed(1) }));

  if (isLoading) return <LoadingState size="panel" />;
  if (isError) return <StateView title={t("loadFailed")} action={<Button onClick={() => void refetch()}>{t("retry")}</Button>} />;
  if (!data?.total && !filtered) return <StateView className="pt-16" title={t("noLogs")} description={t("noLogsHint")} />;
  const facts: [string, ReactNode][] = detail
    ? [
        [t("time"), detail.create_time.replace("T", " ").slice(0, 19)],
        [t("askedBy"), askedBy(detail)],
        [t("queriedAs"), detail.effective_user_name || "—"],
        [t("usedIn"), app(detail)],
        [t("usedRules"), detail.rules.map((rule) => `${rule.table}: ${rule.name || t("unnamedRule")}`).join("; ") || "—"],
        [t("duration"), duration(detail.duration_ms)],
        detail.status === "success" ? [t("rowCount"), detail.row_count] : [t("reason"), reason(detail) || "—"],
      ]
    : [];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Select {...labels} allowClear className="w-36" aria-label={t("result")} placeholder={t("allResults")} value={status}
          options={STATUSES.map((value) => ({ value, label: t(`logStatus.${value}`) }))}
          onClear={() => change(setStatus)(null)} onChange={(value) => change(setStatus)(value as DataQueryLog["status"] | null)} />
        <Select {...labels} allowClear showSearch className="w-48" aria-label={t("askedBy")} placeholder={t("allAskers")} value={asker}
          loading={askers.isLoading}
          options={(askers.data ?? []).map((item) => ({
            value: askerKey(item),
            label: item.name || `${t(`asker.${item.type}`)}${item.id !== null ? ` ${item.id}` : ""}`,
          }))}
          onClear={() => change(setAsker)(null)} onChange={(value) => change(setAsker)(value as string | null)} />
        <DatePicker mode="range" allowOpenRange allowClear className="w-72" aria-label={t("time")} locale={dateLocale} value={range} onChange={change(setRange)} />
        {filtered && <Button variant="text" onClick={handleClear}>{t("clearFilters")}</Button>}
      </div>
      {!data?.total ? (
        <StateView size="panel" title={t("noMatch")} />
      ) : (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-44">{t("time")}</TableHead>
                <TableHead className="w-44">{t("askedBy")}</TableHead>
                <TableHead className="w-40">{t("usedIn")}</TableHead>
                <TableHead>{t("sql")}</TableHead>
                <TableHead className="w-24 text-right">{t("duration")}</TableHead>
                <TableHead className="w-72 pl-8">{t("result")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.data.map((log) => (
                <TableRow key={log.id}>
                  <TableCell className="h-14 whitespace-nowrap tabular-nums">{log.create_time.replace("T", " ").slice(0, 19)}</TableCell>
                  <TableCell className="max-w-0">
                    <span className="block truncate">{askedBy(log)}</span>
                    {as(log) && <span className="block truncate text-caption text-text-3" title={as(log)}>{as(log)}</span>}
                  </TableCell>
                  <TableCell className="max-w-0"><span className="block truncate">{app(log)}</span></TableCell>
                  <TableCell className="max-w-0">
                    <button type="button" className="block w-full truncate text-left font-mono text-xs hover:text-primary"
                      onClick={() => setDetail(log)}>
                      {log.sql_text}
                    </button>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-right tabular-nums">{duration(log.duration_ms)}</TableCell>
                  <TableCell className="max-w-0 pl-8">
                    {log.status === "success" ? (
                      <span className="text-text-2">{t("previewAll", { count: log.row_count })}</span>
                    ) : (
                      <span className="flex items-center gap-2">
                        <Tag className="shrink-0" color={STATUS_COLOR[log.status]}>{t(`logStatus.${log.status}`)}</Tag>
                        <span className="min-w-0 truncate text-text-2" title={reason(log)}>{reason(log)}</span>
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Pagination locale={locale} current={page} pageSize={PAGE_SIZE} total={data.total} showTotal onChange={(next) => setPage(next)} />
        </>
      )}
      {detail && (
        <Modal open size="large" title={t("logDetail")} closeLabel={t("close")} onOpenChange={(open) => !open && setDetail(null)}>
          <dl className="grid grid-cols-[120px_1fr] gap-y-2 py-1 text-sm">
            {facts.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-text-3">{name}</dt>
                <dd className="break-words">{value}</dd>
              </div>
            ))}
          </dl>
          <div className="mb-1.5 mt-4 flex items-center justify-between text-sm">
            <h3 className="font-medium">{t("sql")}</h3>
            <Button variant="text" size="small"
              onClick={() => void copyText(detail.sql_text).then(() => toast.show({ type: "success", message: t("copied") }))}>
              {t("copy")}
            </Button>
          </div>
          <pre className="mb-4 max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md bg-fill-1 p-3 text-xs leading-5">{detail.sql_text}</pre>
        </Modal>
      )}
    </div>
  );
}
