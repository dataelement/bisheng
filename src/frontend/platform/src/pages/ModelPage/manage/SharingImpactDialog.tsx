import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/bs-ui/dialog";
import { Table } from "@/components/bs-ui/table";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import {
  previewSharingChange,
  type SharingPreview,
  type SharingRemovedTenant,
} from "@/controllers/API/llm";
import { displayTenantName } from "@/utils/tenantDisplayName";
import { Alert, Button } from "@bisheng/ui";
import { useCallback, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";

/** Section names of the five system model settings, keyed by settings key. */
export const SETTINGS_SECTION_LABELS: Record<string, string> = {
  linsight_llm: "model.userSelectableModels",
  knowledge_llm: "model.knowledgeBaseModel",
  assistant_llm: "model.assistantModel",
  evaluation_llm: "model.evaluationModel",
  workflow_llm: "model.workflowModel",
};

export interface SharingImpactView {
  providerName: string;
  removedCount: number;
  loading: boolean;
  preview: SharingPreview | null;
}

/** Ask for confirmation before a save takes a provider away from child tenants. */
export function useSharingConfirm() {
  const [view, setView] = useState<SharingImpactView | null>(null);
  const resolver = useRef<((confirmed: boolean) => void) | null>(null);

  const confirm = useCallback(
    async (serverId: number, providerName: string, before: number[], after: number[]) => {
      const removedCount = before.filter((id) => !after.includes(id)).length;
      if (!removedCount) return true;
      setView({ providerName, removedCount, loading: true, preview: null });
      const decision = new Promise<boolean>((resolve) => {
        resolver.current = resolve;
      });
      previewSharingChange(serverId, after)
        // The preview is advice: when it fails the admin may still decide.
        .then((preview) => setView((current) => current && { ...current, loading: false, preview }))
        .catch(() => setView((current) => current && { ...current, loading: false }));
      return decision;
    },
    [],
  );
  const settle = useCallback((confirmed: boolean) => {
    resolver.current?.(confirmed);
    resolver.current = null;
    setView(null);
  }, []);
  return { view, confirm, accept: () => settle(true), cancel: () => settle(false) };
}

function clearedSummary(t: TFunction, row: SharingRemovedTenant) {
  const counts = new Map<string, number>();
  row.cleared_slots.forEach((slot) => counts.set(slot.key, (counts.get(slot.key) ?? 0) + 1));
  if (!counts.size) return t("model.sharingImpactNone");
  return [...counts]
    .map(([key, count]) => t("model.sharingImpactSlots", { section: t(SETTINGS_SECTION_LABELS[key] ?? key), count }))
    .join(t("model.sharingImpactSeparator"));
}

function sourceSummary(t: TFunction, row: SharingRemovedTenant) {
  const entries = Object.entries(row.source_counts).filter(([, count]) => count > 0);
  if (!entries.length) return t("model.sharingImpactNone");
  return entries
    .map(([kind, count]) => t("model.sharingImpactSources", { type: t(`model.removalSourceTypes.${kind}`), count }))
    .join(t("model.sharingImpactSeparator"));
}

interface SharingImpactDialogProps {
  view: SharingImpactView | null;
  onCancel: () => void;
  onConfirm: () => void;
}

export function SharingImpactDialog({ view, ...props }: SharingImpactDialogProps) {
  // The body unmounts on close, so the next confirmation starts with the details folded.
  return view ? <SharingImpactBody view={view} {...props} /> : null;
}

function SharingImpactBody({ view, onCancel, onConfirm }: SharingImpactDialogProps & { view: SharingImpactView }) {
  const { t } = useTranslation("model");
  const [details, setDetails] = useState(false);
  const { preview } = view;
  const removed = preview?.removed ?? [];
  return (
    <Dialog open onOpenChange={(open) => !open && onCancel()}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-2xl grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]">
        <DialogHeader>
          <DialogTitle>{t("model.sharingImpactTitle", { name: view.providerName })}</DialogTitle>
          <DialogDescription>{t("model.sharingImpactDescription", { count: view.removedCount })}</DialogDescription>
        </DialogHeader>
        <div className="min-h-0 max-h-[60vh] space-y-4 overflow-y-auto">
          {view.loading && <LoadingState branded={false} label={t("model.sharingImpactChecking")} />}
          {!view.loading && (!preview || !preview.check_complete) && (
            <Alert type="warning" description={t("model.sharingImpactUnavailable")} />
          )}
          {!!removed.length && (
            <Table aria-label={t("model.sharingImpactSummary")} className="min-w-[24rem] text-body-sm [&_td]:p-2 [&_th]:p-2">
              <thead className="bg-fill-1">
                <tr>
                  <th scope="col" className="text-left font-medium">{t("model.sharingImpactTenant")}</th>
                  <th scope="col" className="text-left font-medium">{t("model.sharingImpactCleared")}</th>
                  <th scope="col" className="text-left font-medium">{t("model.sharingImpactAffected")}</th>
                </tr>
              </thead>
              <tbody>
                {removed.map((row) => (
                  <tr key={row.tenant_id} className="align-top even:bg-fill-1/60">
                    <th scope="row" className="text-left font-normal">
                      {displayTenantName(row.tenant_name) || `#${row.tenant_id}`}
                    </th>
                    <td>{clearedSummary(t, row)}</td>
                    <td>
                      {sourceSummary(t, row)}
                      {details && !!row.sources.length && (
                        <ul className="mt-1 list-disc pl-4 text-text-2">
                          {row.sources.map((source) => (
                            <li key={`${source.type}:${source.id}`}>{source.name}</li>
                          ))}
                          {row.sources_more && <li>{t("model.sharingImpactMore")}</li>}
                        </ul>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
          {removed.some((row) => row.sources.length) && (
            <Button variant="link" size="small" onClick={() => setDetails((value) => !value)}>
              {t(details ? "model.sharingImpactHideDetails" : "model.sharingImpactShowDetails")}
            </Button>
          )}
        </div>
        <DialogFooter>
          <Button variant="outlined" color="default" onClick={onCancel}>
            {t("model.cancel")}
          </Button>
          <Button color="danger" disabled={view.loading} onClick={onConfirm}>
            {t("model.sharingImpactConfirm")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
