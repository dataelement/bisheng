import { sha256Hex } from '~/utils/sha256';

/**
 * Pure helpers for a viewer upload application (F027).
 *
 * Kept free of the HTTP client so they can be unit-tested and reused by both
 * the API module and the hook.
 */

export type UploadRequestItem = {
  index: number;
  name: string;
  size: number;
  sha256: string;
  relative_path: string;
};

export type PickedFile = { file: File; relativePath: string };

/**
 * Client-side batch key. Hex only, so it survives a query string or a log.
 * `crypto.randomUUID` is unavailable outside a secure context (this client is
 * routinely served over plain HTTP on a LAN address), so the bytes come from
 * `getRandomValues`, which is not restricted.
 */
export function newBatchKey(): string {
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `up-${hex}`;
}

/** Drop-point-relative path, with traversal segments removed (the server drops them too). */
export function relativePathOf(file: File): string {
  const raw = (file as File & { webkitRelativePath?: string }).webkitRelativePath;
  const source = raw && raw.trim() ? raw : file.name;
  return source
    .replace(/\\/g, '/')
    .split('/')
    .filter((part) => part && part !== '.' && part !== '..')
    .join('/');
}

export async function declareItems(picked: PickedFile[]): Promise<UploadRequestItem[]> {
  return Promise.all(
    picked.map(async (entry, index) => ({
      index,
      name: entry.file.name,
      size: entry.file.size,
      sha256: await sha256Hex(entry.file),
      relative_path: entry.relativePath,
    })),
  );
}
