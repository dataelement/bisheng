import type { DataTable } from "@/controllers/API/dataSource";
import { useState } from "react";

type Texts = Partial<Pick<DataTable, "label" | "description">>;
type TextKey = keyof Texts;
const KEYS: TextKey[] = ["label", "description"];

/** Only what was typed is kept, so a refreshed table never overwrites it and a value typed back is no change. */
export function useTableDraft(table: DataTable) {
  const [own, setOwn] = useState<Texts>({});
  const [columns, setColumns] = useState<Record<string, Texts>>({});
  const merged = table.columns.map((item) => ({ ...item, ...columns[item.name] }));
  const label = own.label ?? table.label;
  const description = own.description ?? table.description;
  const differs = (left: Texts, right: Texts) => KEYS.filter((key) => left[key] !== right[key]).length;
  const changes =
    differs({ label, description }, table) + table.columns.reduce((sum, item, index) => sum + differs(item, merged[index]), 0);
  return {
    label,
    description,
    columns: merged,
    changes,
    setText: (key: TextKey, value: string) => setOwn((current) => ({ ...current, [key]: value })),
    setColumn: (name: string, key: TextKey, value: string) =>
      setColumns((current) => ({ ...current, [name]: { ...current[name], [key]: value } })),
    reset: () => {
      setOwn({});
      setColumns({});
    },
    form: { label, description, columns: merged.map((item) => ({ name: item.name, label: item.label, description: item.description })) },
  };
}
