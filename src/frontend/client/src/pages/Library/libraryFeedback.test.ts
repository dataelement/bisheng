import { normalizeApiError } from '@bisheng/api-client';
import { libraryCopyLabel, libraryError } from './libraryFeedback';

it.each([
  [18040, 'com_library.writeDenied'],
  [18041, 'api_errors.18041'],
  [18010, 'api_errors.18010'],
  [18024, 'com_storage_quota.insufficient_hint'],
  [18089, 'api_errors.18089'],
  [19402, 'com_storage_quota.insufficient_hint'],
  [19403, 'com_library.tenantLimit'],
  [19404, 'api_errors.19404'],
  [19704, 'api_errors.19704'],
  [25021, 'api_errors.25021'],
  [403, 'com_library.denied'],
  [413, 'com_library.uploadLimit'],
  [507, 'com_library.storageLimit'],
  [503, 'com_library.failed'],
])('explains library error %i without exposing server messages', (code, key) => {
  const error = normalizeApiError({ status_code: code }, { message: 'internal' });
  expect(libraryError(error)).toBe(key);
});

it.each([
  [undefined, 'committed'], [null, 'committed'], [1, 'committed'], [2, 'committed'],
  [3, 'parseFailed'], [6, 'parseTimeout'], [7, 'contentViolation'],
])('distinguishes registration from processing status %s', (processing_status, label) => {
  expect(libraryCopyLabel({ task_id: 't', status: 'committed', processing_status })).toBe('com_library.' + label);
  expect(libraryCopyLabel({ task_id: 't', status: 'approving', processing_status })).toBe('com_library.approving');
});
