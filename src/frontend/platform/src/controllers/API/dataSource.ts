import axios from "@/controllers/request";

const BASE = "/api/v1/data-sources";

export type DbType = "mysql" | "postgresql" | "oracle" | "gaussdb" | "dm";

/** What everybody with use access sees; the connection is only sent to managers (AC-61). */
export interface DataSource {
  id: string;
  name: string;
  description: string;
  db_type: DbType;
  enabled: boolean;
  can_manage: boolean;
  can_delete: boolean;
  host?: string;
  port?: number;
  database_name?: string;
  schema_name?: string;
  username?: string;
  timeout_seconds?: number;
  max_rows?: number;
  update_time?: string;
  open_table_count?: number;
  usage_count?: number;
}

export type SelectableDataSource = Pick<DataSource, "id" | "name" | "description" | "db_type">;

export interface DataSourceForm {
  name: string;
  description: string;
  db_type: DbType;
  host: string;
  port: number;
  database_name: string;
  schema_name: string;
  username: string;
  /** null keeps the stored password. */
  password: string | null;
  timeout_seconds: number;
  max_rows: number;
}

export interface ConnectionCheck {
  /** null: the account's rights could not be determined. */
  can_write: boolean | null;
}

export type ColumnKind = "text" | "number" | "date" | "datetime" | "other";

export interface DataColumn {
  name: string;
  type: string;
  kind: ColumnKind;
  label: string;
  description: string;
  missing: boolean;
  is_new: boolean;
}

export interface DataTable {
  id: string;
  name: string;
  label: string;
  description: string;
  is_open: boolean;
  missing: boolean;
  columns: DataColumn[];
  rule_count: number;
  has_broken_rule: boolean;
}

export type RuleSubjectType = "everyone" | "user" | "department" | "user_group";
export type RuleOperator = "eq" | "ne" | "in" | "not_in" | "gt" | "ge" | "lt" | "le" | "is_null" | "not_null";
export type RuleAttribute = "employee_id" | "user_name" | "department_name" | "department_code" | "group_name";
export type ColumnAccess = "visible" | "masked" | "hidden";

export interface RuleSubject {
  type: RuleSubjectType;
  id: number | null;
  include_children: boolean;
  name?: string;
}

export interface RuleCondition {
  column: string;
  operator: RuleOperator;
  values: (string | number)[];
  attribute: RuleAttribute | null;
}

export interface DataRule {
  id?: string;
  name: string;
  body: {
    subjects: RuleSubject[];
    all_rows: boolean;
    match: "all" | "any";
    conditions: RuleCondition[];
    columns: Record<string, ColumnAccess>;
  };
  broken?: boolean;
}

export type RulePreview =
  | { visible: false; message: string }
  | {
      visible: true;
      rule_id: string;
      columns: { name: string; masked: boolean }[];
      rows: (string | null)[][];
      truncated: boolean;
    };

export interface DataQueryLog {
  id: string;
  asker_type: "user" | "service_account" | "guest";
  asker_name: string;
  effective_user_name: string;
  app_type: string;
  app_name: string;
  sql_text: string;
  rules: { table: string; name: string }[];
  row_count: number;
  duration_ms: number;
  status: "success" | "rejected" | "failed";
  reason: string;
  create_time: string;
}

export async function getDataSourcesApi(): Promise<DataSource[]> {
  return await axios.get(BASE);
}

export async function getSelectableDataSourcesApi(): Promise<SelectableDataSource[]> {
  return await axios.get(`${BASE}/selectable`);
}

export async function getDataSourceTypesApi(): Promise<DbType[]> {
  return await axios.get(`${BASE}/types`);
}

export async function getDataSourceApi(id: string): Promise<DataSource> {
  return await axios.get(`${BASE}/${id}`);
}

export async function createDataSourceApi(form: DataSourceForm): Promise<DataSource> {
  return await axios.post(BASE, form);
}

export async function updateDataSourceApi(id: string, form: DataSourceForm): Promise<DataSource> {
  return await axios.put(`${BASE}/${id}`, form);
}

export async function testDataSourceApi(form: DataSourceForm, id?: string): Promise<ConnectionCheck> {
  return await axios.post(`${BASE}/test`, { ...form, data_source_id: id ?? null });
}

export async function deleteDataSourceApi(id: string): Promise<void> {
  return await axios.delete(`${BASE}/${id}`);
}

export async function setDataSourceStatusApi(id: string, enabled: boolean): Promise<void> {
  return await axios.put(`${BASE}/${id}/status`, { enabled });
}

export async function getDataSourceUsageApi(id: string): Promise<{ total: number }> {
  return await axios.get(`${BASE}/${id}/usages`);
}

export async function getMyDataTablesApi(id: string): Promise<Pick<DataTable, "id" | "name" | "label">[]> {
  return await axios.get(`${BASE}/${id}/my-tables`);
}

export async function getDataTablesApi(id: string): Promise<DataTable[]> {
  return await axios.get(`${BASE}/${id}/tables`);
}

export async function syncDataTablesApi(id: string): Promise<DataTable[]> {
  return await axios.post(`${BASE}/${id}/sync`);
}

export async function openDataTablesApi(id: string, tableIds: string[]): Promise<DataTable[]> {
  return await axios.put(`${BASE}/${id}/open-tables`, { table_ids: tableIds });
}

export async function updateDataTableApi(
  id: string,
  tableId: string,
  form: {
    is_open?: boolean;
    label?: string;
    description?: string;
    columns?: Pick<DataColumn, "name" | "label" | "description">[];
  },
): Promise<DataTable> {
  return await axios.put(`${BASE}/${id}/tables/${tableId}`, form);
}

export async function getDataRulesApi(id: string, tableId: string): Promise<DataRule[]> {
  return await axios.get(`${BASE}/${id}/tables/${tableId}/rules`);
}

export async function saveDataRulesApi(id: string, tableId: string, rules: DataRule[]): Promise<DataRule[]> {
  return await axios.put(`${BASE}/${id}/tables/${tableId}/rules`, {
    rules: rules.map(({ id: ruleId, name, body }) => ({ id: ruleId ?? null, name, body })),
  });
}

export async function previewDataRuleApi(id: string, tableId: string, userId: number): Promise<RulePreview> {
  return await axios.post(`${BASE}/${id}/preview`, { table_id: tableId, user_id: userId });
}

export interface DataQueryAsker {
  type: DataQueryLog["asker_type"];
  id: number | null;
  name: string;
}

export interface DataQueryLogFilter {
  status?: DataQueryLog["status"];
  asker_type?: DataQueryAsker["type"];
  asker_id?: number;
  start_time?: string;
  end_time?: string;
}

export async function getDataQueryAskersApi(id: string): Promise<DataQueryAsker[]> {
  return await axios.get(`${BASE}/${id}/query-logs/askers`);
}

export async function getDataQueryLogsApi(
  id: string,
  page: number,
  pageSize: number,
  filter: DataQueryLogFilter = {},
): Promise<{ data: DataQueryLog[]; total: number }> {
  return await axios.get(`${BASE}/${id}/query-logs`, { params: { page, page_size: pageSize, ...filter } });
}
