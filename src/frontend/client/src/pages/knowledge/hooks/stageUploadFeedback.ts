import { FileStatus } from "~/api/knowledge";
import { NotificationSeverity } from "~/common";

import { dispatchFileChangeApprovalRefresh } from "./fileMutationUtils";
import { partitionUploadMutationResults } from "./fileUploadUtils";

export const REGISTERED_PROCESSING_STATUSES = new Set<FileStatus>([
    FileStatus.UPLOADING,
    FileStatus.WAITING,
    FileStatus.PROCESSING,
    FileStatus.REBUILDING,
]);

type Localize = (key: string, options?: Record<string, unknown>) => string;
type ShowToast = (toast: { message: string; severity: NotificationSeverity }) => void;

export function handleUploadMutationFeedback(
    spaceId: string,
    results: ReturnType<typeof partitionUploadMutationResults>,
    localize: Localize,
    showToast: ShowToast,
    names: ReadonlyMap<string, string>,
): boolean {
    if (results.pending.length > 0) dispatchFileChangeApprovalRefresh(spaceId);
    let destinationUnavailable = false;
    for (const item of results.invalid) {
        // 18074 also covers unrelated approval and upload state errors.
        if (item.errorCode === 18010 || (item.errorCode === 18074
            && item.errorMessage === "The destination folder is being deleted or is in the recycle bin.")) {
            destinationUnavailable = true;
            continue;
        }
        const name = names.get(item.inputId);
        const reason = item.errorMessage;
        const message = name
            ? reason
                ? localize("com_knowledge.file_upload_failed_with_reason", { 0: name, 1: reason })
                : localize("com_knowledge.file_upload_failed", { 0: name })
            : localize("com_knowledge.file_register_failed");
        showToast({ message, severity: NotificationSeverity.ERROR });
    }
    if (destinationUnavailable) {
        showToast({ message: localize("com_knowledge.folder_missing"), severity: NotificationSeverity.ERROR });
    }
    return destinationUnavailable;
}
