import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button, Tag } from "@bisheng/ui";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";
import { showApiError } from "@/controllers/request";
import {
  cancelUploadRequestApi,
  listUploadRequestBacklogApi,
  type UploadRequestBacklogItem,
} from "@/controllers/API/approval";

/**
 * F027: batches that still hold staged storage.
 *
 * This is a governance view, not an approval queue: a pending batch may be
 * healthy and simply waiting. AC-26 makes explicit cancellation the only way
 * such a batch ends, so the only action here is cancel — with a reason, because
 * the applicant and the approvers are told why it ended.
 */
export function UploadRequestBacklogPanel() {
  const { t } = useTranslation("bs");
  const [items, setItems] = useState<UploadRequestBacklogItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [target, setTarget] = useState<UploadRequestBacklogItem | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await listUploadRequestBacklogApi());
    } catch (error) {
      showApiError(error);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const waiting = (seconds: number) => {
    if (!Number.isFinite(seconds) || seconds < 0) return "--";
    if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} ${t("approvalPage.minutesUnit")}`;
    return `${Math.round(seconds / 3600)} ${t("approvalPage.hoursUnit")}`;
  };

  const stored = (bytes: number) => {
    if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  };

  const statusLabel = (status: string) =>
    status === "exception"
      ? t("approvalPage.uploadRequestStatusException")
      : status === "failed"
        ? t("approvalPage.uploadRequestStatusFailed")
        : t("approvalPage.uploadRequestStatusPending");

  const confirmCancel = async () => {
    if (!target || !reason.trim()) return;
    setBusy(true);
    try {
      await cancelUploadRequestApi(target.request_id, reason.trim());
      setTarget(null);
      setReason("");
      await load();
    } catch (error) {
      showApiError(error);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex-1 overflow-y-auto p-6">
      {items.length === 0 ? (
        <div className="flex h-64 flex-col items-center justify-center text-sm text-muted-foreground">
          {loading ? t("common.loading", { defaultValue: "..." }) : t("approvalPage.uploadRequestEmpty")}
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <div key={item.request_id} className="flex items-start justify-between gap-4 rounded-xl border border-border bg-card p-4">
              <div className="min-w-0 space-y-1">
                <div className="flex items-center gap-2">
                  <Tag size="small" color={item.status === "pending" ? "warning" : "danger"}>
                    {statusLabel(item.status)}
                  </Tag>
                  <span className="truncate text-sm text-text-primary">#{item.request_id}</span>
                </div>
                <div className="text-sm text-text-2">
                  {t("approvalPage.uploadRequestSpace")}：{item.space_id}
                  {" · "}
                  {t("approvalPage.uploadRequestApplicant")}：{item.applicant_user_name || item.applicant_user_id}
                </div>
                <div className="text-xs text-text-3">
                  {t("approvalPage.uploadRequestFiles")}：{item.file_count}
                  {" · "}
                  {t("approvalPage.uploadRequestSize")}：{stored(item.total_bytes)}
                  {" · "}
                  {t("approvalPage.uploadRequestWaiting")}：{waiting(item.waiting_seconds)}
                </div>
                {item.error_summary && (
                  <div className="break-all text-xs text-text-3">{item.error_summary}</div>
                )}
              </div>
              <Button variant="outline" size="small" onClick={() => { setTarget(item); setReason(""); }}>
                {t("approvalPage.uploadRequestCancel")}
              </Button>
            </div>
          ))}
        </div>
      )}

      <Dialog open={target !== null} onOpenChange={(open) => { if (!open) setTarget(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("approvalPage.uploadRequestCancelTitle")}</DialogTitle>
          </DialogHeader>
          <div className="space-y-2 py-2">
            <p className="text-sm text-text-2">{t("approvalPage.uploadRequestCancelDesc")}</p>
            <label className="block text-xs text-text-3" htmlFor="upload-request-cancel-reason">
              {t("approvalPage.uploadRequestCancelReason")}
            </label>
            <textarea
              id="upload-request-cancel-reason"
              className="h-20 w-full rounded-md border border-border bg-white p-2 text-sm"
              value={reason}
              maxLength={200}
              onChange={(event) => setReason(event.target.value)}
            />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setTarget(null)} disabled={busy}>
              {t("common.cancel", { defaultValue: "Cancel" })}
            </Button>
            <Button variant="solid" onClick={() => void confirmCancel()} disabled={busy || !reason.trim()}>
              {t("approvalPage.uploadRequestCancelConfirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
