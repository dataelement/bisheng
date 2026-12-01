import request from './request';
import type { UploadRequestItem } from '~/pages/knowledge/uploadRequestItems';

export type { PickedFile, UploadRequestItem } from '~/pages/knowledge/uploadRequestItems';
export { declareItems, newBatchKey, relativePathOf } from '~/pages/knowledge/uploadRequestItems';

/**
 * Viewer upload applications (F027).
 *
 * A batch is declared, filled and then submitted as three calls. The declare
 * call is the idempotency anchor: it is keyed by a client-generated
 * `batch_key`, so retrying after a dropped connection resolves the same request
 * instead of creating a second approval. The server answers with
 * `missing_items` — the indices it still has no bytes for — which is exactly
 * what a retry should send.
 */

type Envelope<T> = { status_code: number; data: T };

export type UploadRequestState = {
  request_id: number;
  status: string;
  instance_id: number | null;
  file_count: number;
  total_bytes: number;
  missing_items: number[];
};

const spacePath = (spaceId: string) => `/api/v1/knowledge/space/${encodeURIComponent(spaceId)}`;

export async function createUploadRequest(
  spaceId: string,
  body: { batch_key: string; parent_id?: number | null; items: UploadRequestItem[] },
): Promise<UploadRequestState> {
  const envelope = (await request.post(`${spacePath(spaceId)}/upload-requests`, {
    batch_key: body.batch_key,
    parent_id: body.parent_id ?? null,
    items: body.items,
  })) as Envelope<UploadRequestState>;
  const state = envelope?.data;
  if (envelope?.status_code !== 200 || !state || typeof state.request_id !== 'number' || !state.request_id) {
    throw new Error('Unverified upload request response');
  }
  return state;
}

export async function putUploadRequestItem(
  spaceId: string,
  requestId: number,
  item: UploadRequestItem,
  file: File,
): Promise<void> {
  const endpoint = `${spacePath(spaceId)}/upload-requests/${requestId}/items/${item.index}`;
  const envelope = await request.putBinary(endpoint, file, {
    headers: { 'Content-Type': 'application/octet-stream' },
    params: { file_name: item.name, size: item.size, sha256: item.sha256 },
  });
  if ((envelope as Envelope<unknown>)?.status_code !== 200) throw new Error('Upload item was not accepted');
}

export async function submitUploadRequest(spaceId: string, requestId: number): Promise<UploadRequestState> {
  const envelope = (await request.post(
    `${spacePath(spaceId)}/upload-requests/${requestId}/submit`,
    {},
  )) as Envelope<UploadRequestState>;
  const state = envelope?.data;
  if (envelope?.status_code !== 200 || !state || typeof state.request_id !== 'number') {
    throw new Error('Unverified upload submit response');
  }
  return state;
}
