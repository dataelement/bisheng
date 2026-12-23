import request from "./request";

export interface SelectableDataSource {
  id: string;
  name: string;
  description: string;
}

/** Enabled data sources the current user may query (F017). */
export async function getSelectableDataSources(): Promise<SelectableDataSource[]> {
  const response = await request.get<{ data: SelectableDataSource[] }>("/api/v1/data-sources/selectable");
  return response.data ?? [];
}
