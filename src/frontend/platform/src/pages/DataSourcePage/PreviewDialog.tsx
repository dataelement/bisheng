import { SubjectSearchUser } from "@/components/bs-comp/permission/SubjectSearchUser";
import type { SelectedSubject } from "@/components/bs-comp/permission/types";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import { previewDataRuleApi, type DataRule, type DataTable, type RulePreview } from "@/controllers/API/dataSource";
import { showApiError } from "@/controllers/request";
import { Alert, Button, Modal, Tag } from "@bisheng/ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";

interface PreviewDialogProps {
  sourceId: string;
  table: DataTable;
  rules: DataRule[];
  onClose: () => void;
}

/** What one person would get from this table right now (AC-29). */
export function PreviewDialog({ sourceId, table, rules, onClose }: PreviewDialogProps) {
  const { t } = useTranslation("dataSource");
  const [person, setPerson] = useState<SelectedSubject | null>(null);
  const [result, setResult] = useState<RulePreview | null>(null);
  const [pending, setPending] = useState(false);
  const handleRun = async () => {
    if (!person) return;
    setPending(true);
    try {
      setResult(await previewDataRuleApi(sourceId, table.id, person.id));
    } catch (error) {
      showApiError(error);
    } finally {
      setPending(false);
    }
  };
  const used = result?.visible ? rules.findIndex((item) => item.id === result.rule_id) : -1;
  return (
    <Modal
      open
      size="large"
      submitting={pending}
      closeLabel={t("close")}
      title={t("previewTitle", { table: table.name })}
      onOpenChange={(open) => !open && onClose()}
      footer={
        result ? (
          <Button variant="outlined" color="default" onClick={() => setResult(null)}>{t("chooseAnother")}</Button>
        ) : (
          <Button loading={pending} disabled={!person} onClick={() => void handleRun()}>{t("previewRun")}</Button>
        )
      }
    >
      {!result ? (
        <div className="flex h-[50vh] min-h-0 flex-col gap-3 py-1">
          <p className="text-sm text-text-3">{t("previewHint")}</p>
          <div className="min-h-0 flex-1 overflow-hidden">
            <SubjectSearchUser resourceType="data_source" resourceId={sourceId} value={person ? [person] : []}
              onChange={(value) => setPerson(value.at(-1) ?? null)} />
          </div>
        </div>
      ) : !result.visible ? (
        <div className="py-1"><Alert type="warning" title={person?.name} description={result.message} /></div>
      ) : (
        <div className="space-y-3 py-1 text-sm">
          <p>
            {t("previewUsed", { name: person?.name, order: used + 1, rule: rules[used]?.name || t("unnamedRule") })}
          </p>
          <div className="overflow-x-auto">
            <Table noScroll>
              <TableHeader>
                <TableRow>
                  {result.columns.map((item) => (
                    <TableHead key={item.name} className="whitespace-nowrap">
                      {item.name} {item.masked && <Tag size="small">{t("columnMode.masked")}</Tag>}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {result.rows.map((row, index) => (
                  <TableRow key={index}>
                    {row.map((cell, position) => (
                      <TableCell key={position} className="max-w-60 truncate whitespace-nowrap">{cell ?? "NULL"}</TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <p className="text-text-3">{t(!result.rows.length ? "previewEmpty" : result.truncated ? "previewTruncated" : "previewAll", { count: result.rows.length })}</p>
        </div>
      )}
    </Modal>
  );
}
