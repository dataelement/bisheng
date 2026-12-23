import { isApiError } from '@bisheng/api-client';
import type { CopyTask } from '~/api/library';

export function libraryError(error: unknown) {
  const status = isApiError(error) ? error.status_code ?? error.httpStatus : null;
  switch (status) {
    case 401: return 'com_library.login';
    case 403:
    case 19000: return 'com_library.denied';
    case 404:
    case 410: return 'com_library.unavailable';
    case 409: return 'com_library.changed';
    case 18040: return 'com_library.writeDenied';
    // SpaceFileSizeLimitError covers both single-file and personal capacity limits.
    case 413:
    case 18024: return 'com_library.uploadLimit';
    case 19402: return 'com_storage_quota.insufficient_hint';
    case 19401:
    case 19403: return 'com_library.tenantLimit';
    case 507: return 'com_library.storageLimit';
    case 18000:
    case 18010:
    case 18020:
    case 18021:
    case 18026:
    case 18041:
    case 19404:
    case 19405:
    case 19703:
    case 19704:
    case 19705:
    case 25020:
    case 25021: return 'api_errors.' + status;
    default: return 'com_library.failed';
  }
}

export function libraryCopyLabel(task: CopyTask) {
  switch (task.status) {
    case 'committed':
      // Registration is complete. Only terminal parser errors are actionable here.
      switch (task.processing_status) {
        case 3: return 'com_library.parseFailed';
        case 6: return 'com_library.parseTimeout';
        case 7: return 'com_library.contentViolation';
        default: return 'com_library.committed';
      }
    case 'failed': return 'com_library.copyFailed';
    case 'rejected': return 'com_library.rejected';
    case 'approving': return 'com_library.approving';
    default: return 'com_library.copying';
  }
}
