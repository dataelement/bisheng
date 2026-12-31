import request from '@/controllers/request';
import type { DshSource, DshTarget } from '@bisheng/api-client';

export type Bundle = DshTarget & {
  version: string;
  installer: string;
  upgrade: string;
  manifest: string;
  blockmap: string | null;
  note: string;
  size: number;
  name: string;
};
export type Release = Bundle & {
  id: string;
  status: 'draft' | 'published' | 'history';
  created_at: string;
  published_at: string | null;
  download_url: string | null;
};
type Settings = {
  revision: string;
  source: DshSource | null;
  auto_check: boolean;
  releases: Release[];
  update_edition: string;
};
const root = '/api/v1/dsh/admin/updates';
const releases = root + '/releases';
export async function readUpdates(signal?: AbortSignal): Promise<Settings> {
  return await request.get(root, { signal });
}
export async function saveUpdates(source: DshSource, auto_check: boolean, revision: string): Promise<Settings> {
  return await request.put(root, { source, auto_check, revision });
}
export async function uploadBundle(file: File, note: string): Promise<Release> {
  const data = new FormData();
  data.append('file', file);
  data.append('note', note);
  return await request.post(releases, data);
}
export async function publishBundle(id: string, previous_id: string | null, revision: string): Promise<Release> {
  return await request.post(releases + '/' + encodeURIComponent(id) + '/publish', { previous_id, revision });
}
export async function removeBundle(id: string): Promise<void> {
  await request.delete(releases + '/' + encodeURIComponent(id));
}
