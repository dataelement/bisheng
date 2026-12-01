import { useCallback, useRef, useState } from 'react';
import {
  createUploadRequest,
  declareItems,
  newBatchKey,
  putUploadRequestItem,
  relativePathOf,
  submitUploadRequest,
  type PickedFile,
  type UploadRequestItem,
  type UploadRequestState,
} from '~/api/knowledgeUploadRequests';
import {
  getMaxFileSizeBytesForFile,
  getMaxFileSizeMBForFile,
} from '../knowledgeUtils';
import type { KnowledgeUiPorts } from '../SpaceDetail/knowledgeSpaceTypes';

/** Same ceiling as a direct folder upload; the server enforces it too. */
const MAX_BATCH_FILES = 1000;

type UploadSizeLimits = Parameters<typeof getMaxFileSizeBytesForFile>[1];

export type UseUploadRequestOptions = {
  spaceId: string;
  currentFolderId?: string;
  canApplyUpload: boolean;
  localize: KnowledgeUiPorts['localize'];
  showToast: KnowledgeUiPorts['showToast'];
  limits: UploadSizeLimits;
  allowedExtensions: readonly string[];
  /** Called once the batch is submitted, with how many files it carries. */
  onSubmitted?: (fileCount: number) => void;
};

type Batch = { key: string; requestId: number; items: UploadRequestItem[] };

/**
 * Viewer upload application: pick → declare → send each file → submit.
 *
 * The batch key survives a failure, so "retry" never creates a second approval
 * for the same selection; it re-declares with the same key, sends only the
 * indices the server still reports as missing, and then submits. Files never
 * appear in the list before the approval — the toast says so explicitly.
 */
export function useUploadRequest({
  spaceId,
  currentFolderId,
  canApplyUpload,
  localize,
  showToast,
  limits,
  allowedExtensions,
  onSubmitted,
}: UseUploadRequestOptions) {
  const fileInputRef = useRef<HTMLInputElement>(null);
  const folderInputRef = useRef<HTMLInputElement>(null);
  const batch = useRef<Batch | null>(null);
  const [applying, setApplying] = useState(false);

  const triggerApplyUpload = useCallback(() => {
    if (!canApplyUpload || applying) return;
    fileInputRef.current?.click();
  }, [canApplyUpload, applying]);

  const triggerApplyUploadFolder = useCallback(() => {
    if (!canApplyUpload || applying) return;
    folderInputRef.current?.click();
  }, [canApplyUpload, applying]);

  const run = useCallback(
    async (picked: PickedFile[]) => {
      if (!canApplyUpload || !picked.length) return;
      setApplying(true);
      try {
        await submitBatch({ spaceId, parentId: currentFolderId, picked, batch, showToast, localize });
        const count = (batch.current?.items.length ?? 0) || picked.length;
        showToast({
          message: localize('com_knowledge.upload_request_submitted', { 0: count }),
          status: 'success',
        });
        onSubmitted?.(count);
        // Keep the key only until the approval lands; a fresh selection is a new
        // batch even when it picks the same files again.
        batch.current = null;
      } catch (error) {
        showToast({
          message: localize('com_knowledge.upload_request_failed'),
          status: 'warning',
        });
        // The batch (and its key) is retained so the next attempt resumes it.
        if (import.meta.env.DEV) console.warn('upload request failed', error);
      } finally {
        setApplying(false);
      }
    },
    [canApplyUpload, currentFolderId, localize, onSubmitted, showToast, spaceId],
  );

  const accept = useCallback(
    (files: File[]) => {
      const limitMb = (name: string) => getMaxFileSizeMBForFile(name, limits);
      const limitBytes = (name: string) => getMaxFileSizeBytesForFile(name, limits);
      if (files.length > MAX_BATCH_FILES) {
        showToast({ message: localize('com_knowledge.upload_request_too_many'), status: 'warning' });
        return;
      }
      const accepted: PickedFile[] = [];
      for (const file of files) {
        const extension = file.name.split('.').pop()?.toLowerCase();
        if (!extension || !allowedExtensions.includes(extension)) {
          showToast({
            message: localize('com_knowledge.upload_request_unsupported', { 0: file.name }),
            status: 'warning',
          });
          return;
        }
        if (file.size > limitBytes(file.name)) {
          showToast({
            message: localize('com_knowledge.upload_request_oversize', {
              name: file.name,
              size: limitMb(file.name),
            }),
            status: 'warning',
          });
          return;
        }
        accepted.push({ file, relativePath: relativePathOf(file) });
      }
      if (!accepted.length) return;
      void run(accepted);
    },
    [allowedExtensions, limits, localize, run, showToast],
  );

  const handleApplyFileChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? []);
      event.target.value = '';
      accept(files);
    },
    [accept],
  );

  const handleApplyFolderChange = useCallback(
    (event: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(event.target.files ?? []);
      event.target.value = '';
      // A folder picker always yields drop-point-relative paths.
      accept(files);
    },
    [accept],
  );

  return {
    applying,
    // Prefixed: these live in the same model object as the direct-upload
    // inputs, and a bare `fileInputRef` would silently shadow theirs.
    applyFileInputRef: fileInputRef,
    applyFolderInputRef: folderInputRef,
    triggerApplyUpload,
    triggerApplyUploadFolder,
    handleApplyFileChange,
    handleApplyFolderChange,
  };
}

async function submitBatch({
  spaceId,
  parentId,
  picked,
  batch,
  showToast,
  localize,
}: {
  spaceId: string;
  parentId?: string;
  picked: PickedFile[];
  batch: { current: Batch | null };
  showToast: KnowledgeUiPorts['showToast'];
  localize: KnowledgeUiPorts['localize'];
}) {
  // A resumed batch keeps its key *and* its declared items: recomputing digests
  // is fine (same bytes), but reusing the key is what makes the server answer
  // with the existing request instead of a second approval.
  const items = batch.current?.items ?? (await declareItems(picked));
  const key = batch.current?.key ?? newBatchKey();
  const parent = parentId ? Number(parentId) : null;

  const state: UploadRequestState = await createUploadRequest(spaceId, {
    batch_key: key,
    parent_id: parent && Number.isSafeInteger(parent) ? parent : null,
    items,
  });
  batch.current = { key, requestId: state.request_id, items };

  const missing = new Set(state.missing_items ?? items.map((item) => item.index));
  const byIndex = new Map(items.map((item) => [item.index, item]));
  // Unchanged here on failure: the caller keeps the batch so the next attempt
  // resumes with the same key and skips everything already staged.
  for (const item of items) {
    if (!missing.has(item.index)) continue;
    const pickedFile = picked[item.index]?.file;
    if (!pickedFile) continue;
    await putUploadRequestItem(spaceId, state.request_id, byIndex.get(item.index) ?? item, pickedFile);
  }

  const submitted = await submitUploadRequest(spaceId, state.request_id);
  if (submitted.status !== 'pending' && submitted.status !== 'exception') {
    throw new Error(`unexpected upload request status: ${submitted.status}`);
  }
  if (submitted.status === 'exception') {
    // The approval configuration could not resolve a route or approver. The
    // bytes are kept and an administrator can fix it; telling the applicant it
    // failed would invite a duplicate submission.
    showToast({ message: localize('com_knowledge.upload_request_pending_exception'), status: 'warning' });
  }
}
