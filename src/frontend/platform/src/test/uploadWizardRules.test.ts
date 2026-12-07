import { describe, expect, it } from "vitest";
import type { TFunction } from "i18next";
import {
  initialWizardStrategy,
  invalidUploadRulesMessage,
  wizardOverrides,
} from "@/pages/KnowledgePage/components/uploadWizardRules";
import { uploadDefaults } from "./uploadWizardFixtures";
const file = (id: string, table = false) => ({
  id,
  fileName: `${id}.${table ? "csv" : "md"}`,
  file_path: `tmp/${id}`,
  suffix: table ? "csv" : "md",
  fileType: table ? ("table" as const) : ("file" as const),
  split_rule: {},
});
const failedField = (run: () => unknown) => {
  try {
    run();
  } catch (error) {
    return (error as { field?: string }).field;
  }
  throw new Error("expected a rule error");
};
describe("legacy upload rule adapter", () => {
  it("preserves zero/false system defaults and the empty auto separator", () => {
    const before = structuredClone(uploadDefaults);
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    expect(wizardOverrides(value, "tmp/doc")).toEqual({
      document: uploadDefaults.document,
      table: uploadDefaults.table,
    });
    expect(uploadDefaults).toEqual(before);
  });
  it("uses each table's selected rule without changing another table", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [
      file("a", true),
      file("b", true),
      file("doc"),
    ]);
    value.applyEachCell = true;
    value.rules.fileList[0].excelRule.slice_length = "22";
    expect(wizardOverrides(value, "tmp/a").table?.slice_length).toBe(22);
    expect(wizardOverrides(value, "tmp/b").table?.slice_length).toBe(10);
    expect(wizardOverrides(value, "tmp/doc").table?.slice_length).toBe(10);
  });
  it("rejects incomplete numeric input instead of silently submitting defaults", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    value.rules.splitMode = "custom";
    value.rules.chunkSize = "";
    expect(() => wizardOverrides(value, "tmp/doc")).toThrow(
      expect.objectContaining({ field: "chunk_size" }),
    );
  });
  it("converts legacy newline editing into parser rules and numeric flags", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    value.rules.splitMode = "custom";
    value.rules.separator = ["\\n\\n"];
    value.rules.retainImages = true;
    value.cellGeneralConfig.append_header = false;
    expect(wizardOverrides(value, "tmp/doc").document).toMatchObject({
      separator: ["\n\n"],
      retain_images: 1,
    });
    expect(wizardOverrides(value, "tmp/doc").table?.append_header).toBe(0);
  });
  it("sends space defaults for inputs the chosen mode hides", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    value.rules.chunkSize = "0";
    value.rules.separator = [];
    value.rules.separatorRule = [];
    value.rules.hierarchyLevel = "";
    expect(wizardOverrides(value, "tmp/doc").document).toEqual(
      uploadDefaults.document,
    );
    value.rules.splitMode = "hierarchical";
    value.rules.hierarchyLevel = "2";
    expect(wizardOverrides(value, "tmp/doc").document).toMatchObject({
      split_mode: "hierarchical",
      hierarchy_level: 2,
      chunk_size: uploadDefaults.document.chunk_size,
    });
  });
  it("names the field that fails in the chosen mode", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    value.rules.splitMode = "custom";
    value.rules.chunkOverlap = "500";
    expect(failedField(() => wizardOverrides(value, "tmp/doc"))).toBe(
      "overlap_exceeds_chunk",
    );
    value.rules.chunkOverlap = "0";
    value.rules.chunkSize = "0";
    const t = ((key: string, values?: object) =>
      values ? `${key}${JSON.stringify(values)}` : key) as unknown as TFunction;
    let caught: unknown;
    try {
      wizardOverrides(value, "tmp/doc");
    } catch (error) {
      caught = error;
    }
    expect(invalidUploadRulesMessage(t, caught)).toBe(
      'f118.field_integer_at_least{"field":"splitLength","min":1}',
    );
  });
  it("checks header rows only when the header is appended", () => {
    const value = initialWizardStrategy(uploadDefaults, 7, [file("doc")]);
    value.cellGeneralConfig.header_start_row = "5";
    value.cellGeneralConfig.header_end_row = "2";
    expect(wizardOverrides(value, "tmp/doc").table).toMatchObject({
      header_start_row: 1,
      header_end_row: 1,
    });
    value.cellGeneralConfig.append_header = true;
    expect(failedField(() => wizardOverrides(value, "tmp/doc"))).toBe(
      "header_range",
    );
  });
});
