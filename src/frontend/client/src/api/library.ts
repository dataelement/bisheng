import request from './request';

type Envelope<T> = { data: T };
export type LibrarySource = 'all' | 'chat' | 'work';
export type LibraryOrder = 'asc' | 'desc';
export type LibraryItem = {
  entry_id: string;
  revision: string;
  name: string;
  source: Exclude<LibrarySource, 'all'>;
  size_bytes: number | null;
  modified_at: string;
  conversation_id?: string | null;
  conversation_kind?: 'chat' | 'linsight' | null;
  actions: ('download' | 'open_conversation' | 'copy' | 'hide' | 'remove')[];
};
export type LibraryList = {
  items: LibraryItem[];
  next_cursor: string | null;
  history_state: 'complete' | 'syncing' | 'partial';
};
export type CopyTask = {
  task_id: string;
  processing_status?: number | null;
  status: 'copying' | 'approving' | 'reconcile' | 'committed' | 'failed' | 'rejected';
};
export type LibraryFilter = { source: LibrarySource; q: string; order: LibraryOrder };
type Destination = { space_id: number; parent_id: number | null; request_id: string };

const base = '/api/v1/workstation/library';
const path = (file: LibraryItem) => base + '/items/' + encodeURIComponent(file.entry_id);
const options = { skip403Redirect: true, showError: false };

export async function listLibrary(filter: LibraryFilter, cursor?: string, signal?: AbortSignal) {
  const response = await request.get<Envelope<LibraryList>>(base + '/items', {
    ...options, params: { ...filter, limit: 20, cursor }, signal,
  });
  return response.data;
}

export async function getLibraryDownload(file: LibraryItem, signal: AbortSignal) {
  const response: Envelope<{ url: string }> = await request.post(
    path(file) + '/download-url', { revision: file.revision }, { ...options, signal },
  );
  const target = response.data.url;
  if (typeof target !== 'string' || !target.trim()) throw new Error('Missing download URL');
  const url = new URL(target, window.location.origin);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) throw new Error('Invalid download URL');
  return url.href;
}

export async function removeLibraryItem(file: LibraryItem, key: string, signal: AbortSignal) {
  await request.delete(path(file), {
    ...options, signal, headers: { 'If-Match': file.revision, 'Idempotency-Key': key },
  });
}

export async function copyLibraryItem(file: LibraryItem, destination: Destination, signal: AbortSignal) {
  const response: Envelope<CopyTask> = await request.post(
    path(file) + '/copies', { revision: file.revision, ...destination }, { ...options, signal },
  );
  return response.data;
}

export async function getLibraryTask(id: string, signal?: AbortSignal) {
  const response = await request.get<Envelope<CopyTask>>(
    base + '/tasks/' + encodeURIComponent(id), { ...options, signal },
  );
  return response.data;
}
