import type { QueryClient } from '@tanstack/react-query';
import type { TFile } from '~/types/chat';
import { QueryKeys } from '~/types/chat';

/**
 * Adds a file to the query cache
 */
export function addFileToCache(queryClient: QueryClient, newfile: TFile) {
  const currentFiles = queryClient.getQueryData<TFile[]>([QueryKeys.files]);

  if (!currentFiles) {
    console.warn('No current files found in cache, skipped updating file query cache');
    return;
  }

  const fileIndex = currentFiles.findIndex((file) => file.file_id === newfile.file_id);

  if (fileIndex > -1) {
    console.warn('File already exists in cache, skipped updating file query cache');
    return;
  }

  queryClient.setQueryData<TFile[]>(
    [QueryKeys.files],
    [
      {
        ...newfile,
      },
      ...currentFiles,
    ],
  );
}

const SIZE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];

/**
 * Format a byte count into a human-readable value.
 * @param withUnit - when true, returns a string with unit suffix (e.g. "17.27MB");
 *                   when false (default), returns the numeric value only (legacy behaviour).
 */
export function formatBytes(bytes: number, decimals?: number, withUnit?: false): number;
export function formatBytes(bytes: number, decimals: number, withUnit: true): string;
export function formatBytes(bytes: number, decimals = 2, withUnit = false): number | string {
  if (bytes === 0) return withUnit ? '0B' : 0;
  const k = 1024;
  const dm = decimals < 0 ? 0 : decimals;
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(k)), SIZE_UNITS.length - 1);
  const value = parseFloat((bytes / Math.pow(k, i)).toFixed(dm));
  return withUnit ? `${value}${SIZE_UNITS[i]}` : value;
}
