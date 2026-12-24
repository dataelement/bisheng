import type { DataTable } from "@/controllers/API/dataSource";
import { Button, SearchInput, StateView, Tag, Tooltip } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useState } from "react";
import { useTranslation } from "react-i18next";

interface TableListProps {
  tables: DataTable[];
  currentId: string;
  syncing: boolean;
  onSelect: (tableId: string) => void;
  onSync: () => void;
}

export function TableList({ tables, currentId, syncing, onSelect, onSync }: TableListProps) {
  const { t } = useTranslation("dataSource");
  const [keyword, setKeyword] = useState("");
  const word = keyword.trim().toLowerCase();
  const matches = tables.filter((item) => `${item.name} ${item.label}`.toLowerCase().includes(word));
  const opened = matches.filter((item) => item.is_open);
  const closed = matches.filter((item) => !item.is_open);
  const row = (table: DataTable) => (
    <li key={table.id}>
      <TableRowButton table={table} current={table.id === currentId} onSelect={onSelect} />
    </li>
  );
  return (
    <nav aria-label={t("tables")} className="hidden w-[272px] shrink-0 flex-col border-r border-border-base pr-3 lg:flex">
      <div className="flex shrink-0 items-center gap-2">
        <SearchInput placeholder={t("searchTable")} value={keyword} onChange={(event) => setKeyword(event.target.value)} />
        <Tooltip content={t("sync")}>
          <Button variant="outlined" color="default" iconOnly aria-label={t("sync")} loading={syncing} onClick={onSync}>
            <Outlined.Refresh />
          </Button>
        </Tooltip>
      </div>
      <p className="shrink-0 px-2 pb-1 pt-3 text-caption text-text-3">
        {t("openedCount", { open: tables.filter((item) => item.is_open).length, total: tables.length })}
      </p>
      <div className="min-h-0 flex-1 overflow-y-auto pb-6">
        <ul className="space-y-0.5">{opened.map(row)}</ul>
        {closed.length > 0 && (
          <>
            <h3 className="px-2 pb-1 pt-4 text-caption text-text-3">{t("notOpened")}</h3>
            <ul className="space-y-0.5">{closed.map(row)}</ul>
          </>
        )}
        {!matches.length && <StateView size="inline" title={t("noMatch")} />}
      </div>
    </nav>
  );
}

function TableRowButton({ table, current, onSelect }: { table: DataTable; current: boolean; onSelect: (tableId: string) => void }) {
  const { t } = useTranslation("dataSource");
  const flag = table.missing
    ? <Tag size="small" color="danger">{t("missing")}</Tag>
    : table.has_broken_rule && table.is_open
      ? <Tag size="small" color="danger">{t("broken")}</Tag>
      : table.is_open && table.columns.some((item) => item.is_new)
        ? <Tag size="small" color="warning">{t("hasNewColumns")}</Tag>
        : table.is_open && <span className="text-caption text-text-3">{t("ruleCount", { count: table.rule_count })}</span>;
  return (
    <button type="button" aria-current={current || undefined} onClick={() => onSelect(table.id)}
      className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-body ${current ? "bg-fill-2" : "hover:bg-fill-1"}`}>
      <span className="min-w-0 flex-1">
        <span className={`block truncate ${current ? "font-medium" : ""} ${table.is_open ? "text-text-1" : "text-text-2"}`} title={table.name}>
          {table.name}
        </span>
        {table.label && <span className="block truncate text-caption text-text-3">{table.label}</span>}
      </span>
      <span className="shrink-0">{flag}</span>
    </button>
  );
}
