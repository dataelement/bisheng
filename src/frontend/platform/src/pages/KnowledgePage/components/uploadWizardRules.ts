import type { TFunction } from "i18next";
import type {
  DocumentProcessingRule,
  ProcessingDefaults,
  ProcessingOverrides,
  SplitMode,
  TableProcessingRule,
} from "@/controllers/API/knowledgeSpace";
import {
  processingDefaultsToDraft,
  validateProcessingDefaultsDraft,
  type InvalidRuleField,
} from "./ProcessingDefaultsEditor";

type NumberInput = number | string;
interface TableInputs {
  slice_length: NumberInput;
  header_start_row: NumberInput;
  header_end_row: NumberInput;
  append_header: boolean | number;
}
export interface WizardFile {
  id: string;
  fileName: string;
  file_path: string;
  suffix: string;
  fileType: "table" | "file";
  split_rule: object;
}
export interface WizardRules {
  knowledgeId: number;
  fileList: {
    id: string;
    fileName: string;
    filePath: string;
    suffix: string;
    fileType: "table" | "file";
    excelRule: TableInputs;
  }[];
  separator: string[];
  separatorRule: ("before" | "after")[];
  chunkSize: NumberInput;
  chunkOverlap: NumberInput;
  hierarchyLevel: NumberInput;
  maxChunkSize: NumberInput;
  splitMode: "auto" | "custom" | "hierarchical";
  appendTitle: boolean;
  retainImages: boolean | number;
  enableFormula: boolean | number;
  forceOcr: boolean | number;
  pageHeaderFooter: boolean | number;
}
export interface WizardStrategy {
  /** Space defaults; they fill in the fields the chosen split mode hides. */
  defaults: ProcessingDefaults;
  rules: WizardRules;
  applyEachCell: boolean;
  cellGeneralConfig: TableInputs;
  strategies: {
    id: string;
    regex: string;
    position: "before" | "after";
    rule: string;
  }[];
}
const flag = (value: boolean | number): 0 | 1 =>
  value === true || value === 1 ? 1 : 0;
const tableRule = (value: TableInputs): TableProcessingRule => ({
  slice_length: Number(value.slice_length),
  header_start_row: Number(value.header_start_row),
  header_end_row: Number(value.header_end_row),
  append_header: flag(value.append_header),
});
export function initialWizardStrategy(
  defaults: ProcessingDefaults,
  spaceId: number,
  files: WizardFile[],
): WizardStrategy {
  const d = defaults.document;
  return {
    defaults,
    rules: {
      knowledgeId: spaceId,
      fileList: files.map((file) => ({
        id: file.id,
        fileName: file.fileName,
        filePath: file.file_path,
        suffix: file.suffix,
        fileType: file.fileType,
        excelRule: { ...defaults.table },
      })),
      separator: d.separator.slice(),
      separatorRule: d.separator_rule.slice(),
      chunkSize: d.chunk_size,
      chunkOverlap: d.chunk_overlap,
      hierarchyLevel: d.hierarchy_level,
      maxChunkSize: d.max_chunk_size,
      splitMode: d.split_mode,
      appendTitle: d.append_title,
      retainImages: d.retain_images,
      enableFormula: d.enable_formula,
      forceOcr: d.force_ocr,
      pageHeaderFooter: d.filter_page_header_footer,
    },
    applyEachCell: false,
    cellGeneralConfig: { ...defaults.table },
    strategies: d.separator.map((regex, i) => ({
      id: String(i),
      regex: regex.replace(/\n/g, "\\n"),
      position: d.separator_rule[i],
      rule: "",
    })),
  };
}
export function wizardOverrides(
  strategy: WizardStrategy,
  path: string,
): ProcessingOverrides {
  const r = strategy.rules;
  const file = r.fileList.find((item) => item.filePath === path);
  const table =
    strategy.applyEachCell && file?.fileType === "table"
      ? file.excelRule
      : strategy.cellGeneralConfig;
  if (!table) throw new Error("Missing file rule");
  const document: DocumentProcessingRule = {
    split_mode: r.splitMode,
    separator: r.separator.map((s) => s.replace(/\\n/g, "\n")),
    separator_rule: r.separatorRule,
    chunk_size: Number(r.chunkSize),
    chunk_overlap: Number(r.chunkOverlap),
    hierarchy_level: Number(r.hierarchyLevel),
    max_chunk_size: Number(r.maxChunkSize),
    append_title: Boolean(r.appendTitle),
    retain_images: flag(r.retainImages),
    force_ocr: flag(r.forceOcr),
    enable_formula: flag(r.enableFormula),
    filter_page_header_footer: flag(r.pageHeaderFooter),
  };
  const fallback = strategy.defaults;
  // Hidden inputs of other modes may hold stale drafts; send the space defaults instead.
  for (const key of SPLIT_FIELDS)
    if (!MODE_FIELDS[r.splitMode]?.includes(key))
      Object.assign(document, { [key]: fallback.document[key] });
  const tableValue = tableRule(table);
  if (!tableValue.append_header) {
    tableValue.header_start_row = fallback.table.header_start_row;
    tableValue.header_end_row = fallback.table.header_end_row;
  }
  const result = validateProcessingDefaultsDraft(
    processingDefaultsToDraft({ schema_version: 1, document, table: tableValue }),
  );
  if (!result.ok) throw new InvalidUploadRulesError(result.field);
  return { document: result.value.document, table: result.value.table };
}
const SPLIT_FIELDS = [
  "separator",
  "separator_rule",
  "chunk_size",
  "chunk_overlap",
  "hierarchy_level",
  "max_chunk_size",
  "append_title",
] as const satisfies readonly (keyof DocumentProcessingRule)[];
const MODE_FIELDS: Record<SplitMode, readonly (typeof SPLIT_FIELDS)[number][]> = {
  auto: [],
  custom: ["separator", "separator_rule", "chunk_size", "chunk_overlap"],
  hierarchical: ["hierarchy_level", "max_chunk_size", "append_title"],
};
export class InvalidUploadRulesError extends Error {
  constructor(readonly field?: InvalidRuleField) {
    super("Invalid upload rules");
  }
}
const FIELD_RANGES: Partial<
  Record<InvalidRuleField, [label: string, min: number, max?: number]>
> = {
  chunk_size: ["splitLength", 1],
  chunk_overlap: ["chunkOverlap", 0],
  hierarchy_level: ["splitLevel", 1, 6],
  max_chunk_size: ["maxChunkSize", 1],
  slice_length: ["maxRowsPerSegment", 1],
  header_start_row: ["f118.header_start", 1],
  header_end_row: ["f118.header_end", 1],
};
/** Names the failing field; `t` must be bound to the knowledge namespace. */
export function invalidUploadRulesMessage(t: TFunction, error: unknown): string {
  const field = error instanceof InvalidUploadRulesError ? error.field : undefined;
  if (field === "overlap_exceeds_chunk") return t("overlapGreaterThanChunkSize");
  if (field === "header_range") return t("minRowGreaterThanMaxRow");
  if (field === "separator") return t("addAtLeastOneSplitRule");
  const range = field && FIELD_RANGES[field];
  if (!range) return t("f118.invalid_defaults");
  const [label, min, max] = range;
  return max === undefined
    ? t("f118.field_integer_at_least", { field: t(label), min })
    : t("f118.field_integer_between", { field: t(label), min, max });
}
