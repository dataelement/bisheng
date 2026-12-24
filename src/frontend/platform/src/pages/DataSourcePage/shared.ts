import type { DbType } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { isApiError } from "@bisheng/api-client";
import { notification } from "@bisheng/ui";
import type { TFunction } from "i18next";

export const tablesKey = (sourceId: string) => ["data-tables", sourceId];

/** Product names, the same in every language. */
export const DB_TYPE_NAMES: Record<DbType, string> = {
  mysql: "MySQL",
  postgresql: "PostgreSQL",
  oracle: "Oracle",
  gaussdb: "GaussDB",
  dm: "DM8",
};

export const DEFAULT_PORTS: Record<DbType, number> = {
  mysql: 3306,
  postgresql: 5432,
  oracle: 1521,
  gaussdb: 5432,
  dm: 5236,
};

/** The database name of MySQL and DM8 already is the schema. */
export const HAS_SCHEMA: Record<DbType, boolean> = {
  mysql: false,
  postgresql: true,
  oracle: true,
  gaussdb: true,
  dm: false,
};

export const tableLabel = (table: { name: string; label: string }) =>
  table.label ? `${table.name} (${table.label})` : table.name;

const CONNECTION_FAILED = 28302;

/** Why the database could not be reached, or null for any other error. */
export const connectionReason = (error: unknown) =>
  (isApiError(error) && error.status_code === CONNECTION_FAILED && (error.data as { reason?: string })?.reason) || null;

/** A failed connection says why: that is what the manager has to fix (AC-03). */
export function showDataSourceError(error: unknown, t: TFunction) {
  const reason = connectionReason(error);
  if (!reason) return void showApiError(error);
  notification.open({ type: "error", title: t("connectFailed"), description: t(`connectReason.${reason}`) });
}
