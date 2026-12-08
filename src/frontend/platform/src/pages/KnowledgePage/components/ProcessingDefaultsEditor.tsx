import { Tabs } from "@bisheng/ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import FileUploadSplitStrategy, {
  ruleI18nMap,
} from "./FileUploadSplitStrategy";
import type {
  DocumentProcessingRule,
  ProcessingDefaults,
  SeparatorRule,
  TableProcessingRule,
} from "@/controllers/API/knowledgeSpace";
import {
  DocumentProcessingDefaultsFields,
  type DocumentProcessingDefaultsDraft,
} from "./DocumentProcessingDefaultsFields";
import {
  TableProcessingDefaultsFields,
  type TableProcessingDefaultsDraft,
} from "./RuleTable";

export interface ProcessingDefaultsDraft {
  schema_version: 1;
  document: DocumentProcessingDefaultsDraft;
  table: TableProcessingDefaultsDraft;
  pendingPattern: string;
  pendingPosition: SeparatorRule;
}
interface ProcessingDefaultsEditorProps {
  value: ProcessingDefaultsDraft;
  onChange: (value: ProcessingDefaultsDraft) => void;
  disabled?: boolean;
  compact?: boolean;
  fileScope?: "document" | "table" | "specialized";
  fileSuffix?: string;
}
type DraftValidation =
  | { ok: true; value: ProcessingDefaults }
  | {
      ok: false;
      reason: "invalid_defaults" | "pending_separator";
      field?: InvalidRuleField;
    };
/** The first field that failed, so callers can name it in their message. */
export type InvalidRuleField =
  | "chunk_size"
  | "chunk_overlap"
  | "overlap_exceeds_chunk"
  | "hierarchy_level"
  | "max_chunk_size"
  | "separator"
  | "slice_length"
  | "header_start_row"
  | "header_end_row"
  | "header_range";

export function processingDefaultsToDraft(
  value: ProcessingDefaults,
): ProcessingDefaultsDraft {
  return {
    schema_version: 1,
    document: {
      ...value.document,
      separator: value.document.separator.slice(),
      separator_rule: value.document.separator_rule.slice(),
    },
    table: { ...value.table },
    pendingPattern: "",
    pendingPosition: "after",
  };
}
function integer(
  value: number | null,
  min: number,
  max = Number.MAX_SAFE_INTEGER,
): value is number {
  return (
    value !== null &&
    Number.isSafeInteger(value) &&
    value >= min &&
    value <= max
  );
}
export function validateProcessingDefaultsDraft(
  draft: ProcessingDefaultsDraft,
): DraftValidation {
  const d = draft.document,
    t = draft.table;
  if (draft.pendingPattern !== "")
    return { ok: false, reason: "pending_separator" };
  const checks: [InvalidRuleField | undefined, boolean][] = [
    [undefined, draft.schema_version === 1],
    [undefined, ["auto", "custom", "hierarchical"].includes(d.split_mode)],
    ["chunk_size", integer(d.chunk_size, 1)],
    ["chunk_overlap", integer(d.chunk_overlap, 0)],
    ["overlap_exceeds_chunk", Number(d.chunk_overlap) <= Number(d.chunk_size)],
    ["hierarchy_level", integer(d.hierarchy_level, 1, 6)],
    ["max_chunk_size", integer(d.max_chunk_size, 1)],
    ["slice_length", integer(t.slice_length, 1)],
    ["header_start_row", integer(t.header_start_row, 1)],
    ["header_end_row", integer(t.header_end_row, 1)],
    ["header_range", Number(t.header_start_row) <= Number(t.header_end_row)],
    [undefined, typeof d.append_title === "boolean"],
    [
      undefined,
      [
        d.retain_images,
        d.force_ocr,
        d.enable_formula,
        d.filter_page_header_footer,
        t.append_header,
      ].every((flag) => flag === 0 || flag === 1),
    ],
    [
      "separator",
      Array.isArray(d.separator) &&
        d.separator.length > 0 &&
        d.separator.every((token) => typeof token === "string"),
    ],
    [
      undefined,
      Array.isArray(d.separator) &&
        Array.isArray(d.separator_rule) &&
        d.separator.length === d.separator_rule.length &&
        d.separator_rule.every(
          (position) => position === "before" || position === "after",
        ),
    ],
  ];
  const failed = checks.find(([, ok]) => !ok);
  if (failed) return { ok: false, reason: "invalid_defaults", field: failed[0] };
  // Every number was checked above; the list form just loses TS narrowing.
  const doc = d as DocumentProcessingRule,
    tab = t as TableProcessingRule;
  return {
    ok: true,
    value: {
      schema_version: 1,
      document: {
        split_mode: d.split_mode,
        separator: d.separator.slice(),
        separator_rule: d.separator_rule.slice(),
        chunk_size: doc.chunk_size,
        chunk_overlap: doc.chunk_overlap,
        hierarchy_level: doc.hierarchy_level,
        append_title: d.append_title,
        max_chunk_size: doc.max_chunk_size,
        retain_images: d.retain_images,
        force_ocr: d.force_ocr,
        enable_formula: d.enable_formula,
        filter_page_header_footer: d.filter_page_header_footer,
      },
      table: {
        slice_length: tab.slice_length,
        header_start_row: tab.header_start_row,
        header_end_row: tab.header_end_row,
        append_header: t.append_header,
      },
    },
  };
}

/** UI-only pending input never enters the persisted rule. */
export function ProcessingDefaultsEditor({
  value,
  onChange,
  disabled = false,
  compact = false,
  fileScope,
  fileSuffix,
}: ProcessingDefaultsEditorProps) {
  const { t } = useTranslation("knowledge");
  const [active, setActive] = useState("documents");
  const document = value.document;
  const validation = validateProcessingDefaultsDraft(value);
  const documentPanel = (
    <DocumentProcessingDefaultsFields
      value={document}
      disabled={disabled}
      compact={compact}
      fileSuffix={fileSuffix}
      onChange={(next) => onChange({ ...value, document: next })}
    >
      {document.split_mode === "custom" && (
        <FileUploadSplitStrategy
          disabled={disabled}
          compact={compact}
          pending={value.pendingPattern}
          pendingPosition={value.pendingPosition}
          onPositionChange={(pendingPosition) =>
            onChange({ ...value, pendingPosition })
          }
          onPendingChange={(pendingPattern) =>
            onChange({ ...value, pendingPattern })
          }
          data={document.separator.map((regex, index) => ({
            id: String(index),
            regex,
            position: document.separator_rule[index],
            rule: ruleI18nMap[regex]
              ? t(`predefinedRules.${ruleI18nMap[regex]}.desc`)
              : t("customRule"),
          }))}
          onChange={(strategies, added) =>
            onChange({
              ...value,
              pendingPattern: added ? "" : value.pendingPattern,
              document: {
                ...document,
                separator: strategies.map((rule) => rule.regex),
                separator_rule: strategies.map((rule) => rule.position),
              },
            })
          }
        />
      )}
    </DocumentProcessingDefaultsFields>
  );
  const tablePanel = (
    <TableProcessingDefaultsFields
      value={value.table}
      disabled={disabled}
      onChange={(table) => onChange({ ...value, table })}
    />
  );
  return (
    <div className="space-y-4">
      {fileScope === "specialized" ? (
        <p>{t("f118.specialized_processing_rules")}</p>
      ) : fileScope === "document" ? (
        documentPanel
      ) : fileScope === "table" ? (
        tablePanel
      ) : (
        <Tabs
          activeKey={active}
          onChange={setActive}
          className={compact ? "[&>[role=tabpanel]]:pt-4" : undefined}
          items={[
            {
              key: "documents",
              label: t("f118.documents"),
              children: documentPanel,
            },
            {
              key: "tables",
              label: t("f118.tables"),
              children: (
                <>
                  {compact && (
                    <h3 className="mb-4 text-base font-medium">
                      {t("splitSettings")}
                    </h3>
                  )}
                  <TableProcessingDefaultsFields
                    value={value.table}
                    disabled={disabled}
                    onChange={(table) => onChange({ ...value, table })}
                  />
                </>
              ),
            },
          ]}
        />
      )}
      {!validation.ok && (
        <p role="alert" className="text-sm text-red-500">
          {t(`f118.${validation.reason}`)}
        </p>
      )}
    </div>
  );
}
