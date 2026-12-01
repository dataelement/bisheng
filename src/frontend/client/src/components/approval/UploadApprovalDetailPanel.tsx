import { useCallback, useEffect, useState } from 'react';
import { readUploadRequest, readUploadRequestFilePreview, type UploadRequestFilePreview } from '~/api/approval';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '~/components/ui/Dialog';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';

/**
 * Approval detail for a viewer's staged upload batch (F027).
 *
 * The generic panel would print this scenario's snapshot as key/value pairs and
 * render the file list as `[object Object]`; an approver needs the space, the
 * target folder and the files as a table, which is the whole point of asking
 * them. Execution progress (which files landed after approval) comes from the
 * batch ledger, because that is the only place that knows.
 */

export const UPLOAD_APPROVAL_SCENARIO = 'knowledge_space_upload_request';

/**
 * Snapshot keys the generic key/value grid must not render for this scenario:
 * the dedicated panel renders them properly (the file list as a table, sizes as
 * bytes) and `[object Object]` rows would only add noise.
 */
export const UPLOAD_APPROVAL_SNAPSHOT_KEYS = new Set([
  'request_id',
  'space_id',
  'space_name',
  'parent_id',
  'parent_name',
  'file_count',
  'total_bytes',
  'files',
  'files_truncated',
  'tenant_id',
  'space_type',
]);

export function isUploadApprovalScenario(code?: string | null): boolean {
  return code === UPLOAD_APPROVAL_SCENARIO;
}

type UploadedFile = {
  index?: number;
  name?: string;
  size?: number;
  relative_path?: string;
  state?: string;
  file_id?: number | null;
};

/** How to render a parsed preview, decided from the file name alone. */
export function previewKindOf(fileName?: string | null): 'image' | 'pdf' | 'text' {
  const ext = (fileName || '').split('?')[0].split('.').pop()?.toLowerCase() || '';
  if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'].includes(ext)) return 'image';
  if (ext === 'pdf') return 'pdf';
  return 'text';
}

type BatchDetail = {
  request_id: number;
  status: string;
  file_count: number;
  total_bytes: number;
  done_count: number;
  error_summary?: string | null;
  files: UploadedFile[];
};

function formatBytes(bytes?: number | null): string {
  const value = typeof bytes === 'number' && Number.isFinite(bytes) && bytes >= 0 ? bytes : 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

/** Only the states where the ledger has something the snapshot does not. */
const LEDGER_STATES = new Set(['executing', 'executed', 'failed', 'execute_failed']);

export function UploadApprovalDetailPanel({
  detail,
}: {
  detail: { scenario_code?: string | null; detail_snapshot?: Record<string, unknown> | null; payload_snapshot?: Record<string, unknown> | null; status?: string | null; instance_status?: string | null };
}) {
  const localize = useLocalize();
  const detailSnapshot = detail.detail_snapshot ?? {};
  const payloadSnapshot = detail.payload_snapshot ?? {};
  /**
   * `detail_snapshot` is what the panel normally renders, but it is a projection
   * from an earlier build: an instance created before a field was added to it
   * simply will not have that field. Falling back per-key (not per-object) keeps
   * old in-flight instances usable instead of silently disabling their actions —
   * that is exactly how the file preview link stopped working.
   */
  const snapshot: Record<string, unknown> = { ...payloadSnapshot, ...detailSnapshot };
  const files = Array.isArray(snapshot.files) ? (snapshot.files as UploadedFile[]) : [];
  const truncated = snapshot.files_truncated === true;
  const requestId = typeof snapshot.request_id === 'number' && snapshot.request_id > 0 ? snapshot.request_id : null;
  const status = detail.instance_status ?? detail.status ?? '';
  const [ledger, setLedger] = useState<BatchDetail | null>(null);
  const [previewOf, setPreviewOf] = useState<{ file: UploadedFile; index: number } | null>(null);
  const [preview, setPreview] = useState<UploadRequestFilePreview | null>(null);
  const [previewError, setPreviewError] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);

  const openPreview = useCallback(
    (file: UploadedFile) => {
      if (!requestId || typeof file.index !== 'number') return;
      setPreviewOf({ file, index: file.index });
      setPreview(null);
      setPreviewError(false);
      setPreviewLoading(true);
      void readUploadRequestFilePreview(requestId, file.index)
        .then((data) => setPreview(data))
        // An approver who cannot read one file still has to be able to decide;
        // the failure is shown inside the dialog, never as a page-level error.
        .catch(() => setPreviewError(true))
        .finally(() => setPreviewLoading(false));
    },
    [requestId],
  );

  useEffect(() => {
    let cancelled = false;
    if (!requestId || !LEDGER_STATES.has(status)) {
      setLedger(null);
      return () => { cancelled = true; };
    }
    void readUploadRequest(requestId)
      .then((data) => { if (!cancelled) setLedger(data as BatchDetail); })
      // Progress is a decoration; the approval decision must not depend on it.
      .catch(() => { if (!cancelled) setLedger(null); });
    return () => { cancelled = true; };
  }, [requestId, status]);

  const rows: [string, string][] = [
    [localize('com_approval_field_business_target'), String(snapshot.space_name ?? '--')],
    [localize('com_knowledge.upload_request_target_folder'), String(snapshot.parent_name || localize('com_knowledge.upload_request_root'))],
    [localize('com_knowledge.upload_request_file_count'), String(snapshot.file_count ?? files.length)],
    [localize('com_knowledge.upload_request_total_size'), formatBytes(Number(snapshot.total_bytes ?? 0))],
  ];
  if (ledger) {
    rows.push([localize('com_knowledge.upload_request_done_count'), `${ledger.done_count} / ${ledger.file_count}`]);
  }

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-fill-2 bg-fill-2">
        {rows.map(([label, value]) => (
          <div key={label} className="bg-white px-3 py-2">
            <div className="text-[12px] text-text-3">{label}</div>
            <div className="mt-1 text-[14px] text-text-primary break-all">{value}</div>
          </div>
        ))}
      </div>

      {status === 'exception' && (
        // AC-09: the applicant was told "submitted"; the approver must not read
        // that as "approved". Nothing here can be decided until an administrator
        // fixes the flow.
        <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] text-amber-800">
          {localize('com_knowledge.upload_request_approval_pending_config')}
        </div>
      )}
      {(status === 'execute_failed' || ledger?.status === 'failed') && ledger?.error_summary && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-[13px] text-red-700 break-all">
          {ledger.error_summary}
        </div>
      )}

      {files.length > 0 && (
        <div>
          <div className="mb-2 text-[14px] font-medium text-text-primary">
            {localize('com_knowledge.upload_request_files')}
          </div>
          <div className="overflow-hidden rounded-lg border border-fill-2">
            <div className="grid grid-cols-[1fr_100px_90px] gap-2 border-b border-fill-2 bg-fill-1 px-3 py-2 text-[12px] text-text-3">
              <span>{localize('com_knowledge.upload_request_file_name')}</span>
              <span className="text-right">{localize('com_knowledge.upload_request_file_size')}</span>
              <span className="text-right">{localize('com_knowledge.upload_request_file_state')}</span>
            </div>
            {files.map((file, index) => (
              <div
                key={`${file.relative_path ?? file.name ?? index}`}
                className={cn('grid grid-cols-[1fr_100px_90px] gap-2 px-3 py-2 text-[13px]', index % 2 === 1 && 'bg-fill-1/60')}
              >
                <button
                  type="button"
                  className="min-w-0 truncate text-left text-text-primary underline-offset-2 hover:text-primary hover:underline disabled:cursor-default disabled:no-underline"
                  title={file.relative_path ?? file.name}
                  disabled={typeof file.index !== 'number'}
                  onClick={() => typeof file.index === 'number' && openPreview(file)}
                >
                  {file.relative_path ?? file.name}
                </button>
                <span className="text-right text-text-3">{formatBytes(file.size)}</span>
                <span className="text-right text-text-2">
                  {file.state === 'done'
                    ? localize('com_knowledge.upload_request_state_done')
                    : localize('com_knowledge.upload_request_state_pending')}
                </span>
              </div>
            ))}
            {truncated && (
              <div className="border-t border-fill-2 px-3 py-2 text-[12px] text-text-3">
                {localize('com_knowledge.upload_request_truncated', { 0: snapshot.file_count ?? files.length })}
              </div>
            )}
          </div>
        </div>
      )}
      {previewOf && (
        <Dialog open onOpenChange={(open) => { if (!open) setPreviewOf(null); }}>
          <DialogContent className="max-w-3xl">
            <DialogHeader>
              <DialogTitle className="truncate">{previewOf.file.relative_path ?? previewOf.file.name}</DialogTitle>
              <DialogDescription>
                {localize('com_knowledge.upload_request_preview_hint')}
              </DialogDescription>
            </DialogHeader>
            <div className="max-h-[70vh] overflow-auto">
              {previewLoading && (
                <div className="py-10 text-center text-[13px] text-text-3">{localize('com_ui_loading')}</div>
              )}
              {previewError && (
                <div className="py-10 text-center text-[13px] text-danger">
                  {localize('com_knowledge.upload_request_preview_failed')}
                </div>
              )}
              {preview && (
                <PreviewBody file={previewOf.file} preview={preview} localize={localize} />
              )}
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

/**
 * Render whatever the server could parse. Images and PDFs are shown as-is via
 * the staged object's share link; everything else falls back to the parsed text
 * chunks, which is what the applicant sees before uploading.
 */
function PreviewBody({
  file,
  preview,
  localize,
}: {
  file: UploadedFile;
  preview: UploadRequestFilePreview;
  localize: ReturnType<typeof useLocalize>;
}) {
  const kind = previewKindOf(file.name ?? preview.file_name);
  if (kind === 'image' && preview.file_url) {
    return (
      <img
        src={preview.file_url}
        alt={file.name ?? preview.file_name}
        className="mx-auto max-h-[60vh] object-contain"
      />
    );
  }
  if (kind === 'pdf' && preview.file_url) {
    return <iframe src={preview.file_url} title={file.name ?? preview.file_name} className="h-[60vh] w-full" />;
  }
  const text = (preview.chunks || [])
    .map((chunk) => (typeof chunk.text === 'string' ? chunk.text : ''))
    .filter(Boolean)
    .join('\n\n');
  if (text) {
    return (
      <pre className="whitespace-pre-wrap break-words rounded-md bg-fill-1 p-3 text-[13px] leading-relaxed text-text-1">
        {text}
      </pre>
    );
  }
  return (
    <div className="py-10 text-center text-[13px] text-text-3">
      {localize('com_knowledge.upload_request_preview_empty')}
    </div>
  );
}
