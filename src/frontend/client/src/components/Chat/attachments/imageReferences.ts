import type { ChatMessage } from '@bisheng/chat/core';
import type { ArtifactFile } from '~/components/Linsight/Artifacts/artifactUtils';
import { isChatImage } from '~/common/chatAccept';

export type ReferenceImage = {
  id: string;
  name: string;
  source: 'original' | 'generated' | 'workspace';
  directory?: string;
  artifact?: ArtifactFile;
  contentHash?: string;
};

export type SelectedImage = {
  id: string;
  name: string;
  previewUrl?: string;
  relativePath?: string;
  image?: ReferenceImage;
  fileId?: string;
  filePath?: string;
  content_hash?: string;
  isUploading?: boolean;
  uploadError?: string;
};

export const referenceKey = (source: ReferenceImage) =>
  [source.artifact ? 'workspace' : 'assistant', source.artifact?.versionId, source.id].join(':');

// Paths in a signed URL or service storage key must never be shown to the user.
function workspaceDirectory(file: ArtifactFile) {
  const path = file.file_path ?? file.file_url;
  const match = path.match(/^\/?(?:output|uploads)\/([^?#]+)\/[^/?#]+$/);
  return match && !match[1].includes('..') ? match[1] : undefined;
}

export function workspaceImages(files: ArtifactFile[], conversationId: string) {
  const available = new Map<string, ReferenceImage>();
  if (!conversationId || conversationId === 'new') return [];
  for (const file of files) {
    if (!isChatImage(file.file_name) || (file.source === 'upload' && !file.previewAsImage)) continue;
    if (file.attachment && file.attachment.conversationId !== conversationId) continue;
    const id = file.file_id && file.file_id !== file.file_url ? String(file.file_id) : file.workspaceFileId;
    if (!id || /[/?#\\]/.test(id)) continue;
    const image: ReferenceImage = {
      id, name: file.file_name,
      source: file.source === 'upload' ? 'original' : file.directUrl ? 'generated' : 'workspace',
      directory: workspaceDirectory(file), artifact: file,
    };
    available.set(referenceKey(image), image);
  }
  return [...available.values()];
}

export function assistantImages(messages: ChatMessage[]) {
  const available = new Map<string, ReferenceImage>();
  for (const message of messages) {
    for (const file of message.files) {
      if (!file.id || !isChatImage(file.name) || file.warning === 'format_mismatch' ||
          !String(file.raw.file_url ?? file.url).includes('/assistant/runtime/files/')) continue;
      const image: ReferenceImage = {
        id: file.id, name: file.name, source: message.kind === 'user' ? 'original' : 'generated',
        contentHash: file.contentHash,
      };
      const key = referenceKey(image);
      const previous = available.get(key);
      if (previous) image.source = previous.source;
      available.set(key, image);
    }
  }
  return [...available.values()];
}

export const isReadyImage = (file: SelectedImage) =>
  isChatImage(file.name) && !file.isUploading && !file.uploadError;

// Only swap image slots, keeping interleaved documents and their paths in place.
export function moveImage<T extends SelectedImage>(files: T[], id: string, offset: -1 | 1) {
  const slots = files.flatMap((file, index) => isReadyImage(file) ? [index] : []);
  const at = slots.findIndex(slot => files[slot].id === id);
  const target = slots[at + offset];
  if (at < 0 || target === undefined) return files;
  const next = [...files];
  [next[slots[at]], next[target]] = [files[target], files[slots[at]]];
  return next;
}

export function workspaceSelector(file: { workspace_file_id: string; workspace_version_id?: string; file_name: string }) {
  return {
    workspace_file_id: file.workspace_file_id,
    file_name: file.file_name,
    ...(file.workspace_version_id ? { workspace_version_id: file.workspace_version_id } : {}),
  };
}

type ComposerFile = SelectedImage & {
  context_id?: string;
  type?: string;
  warning?: string;
  size?: number;
  parsingStatus?: string;
  mediaPreviewUrl?: string;
  mediaCoverUrl?: string;
  cover_filepath?: string;
  mediaDurationSec?: number;
};

// Both the progress rail and the final send read this projection in the user's order.
export function completedAttachments(files: ComposerFile[]) {
  return files.filter(file => file.id && !file.isUploading && (file.filePath || file.image?.artifact))
    .map(file => ({
      clientId: String(file.id),
      file_id: file.fileId || file.id,
      filepath: file.filePath,
      ...(file.image?.artifact ? {
        workspace_file_id: file.image.id, workspace_version_id: file.image.artifact.versionId,
      } : {}),
      type: file.type,
      name: file.name,
      filename: file.name,
      file_name: file.name,
      context_id: file.context_id,
      content_hash: file.content_hash,
      warning: file.warning,
      relative_path: file.relativePath && file.relativePath !== file.name ? file.relativePath : undefined,
      size: file.size,
      parsing_status: file.parsingStatus || 'completed',
      parsingState: file.parsingStatus && !['completed', 'failed'].includes(file.parsingStatus) ? 'parsing' : undefined,
      previewUrl: file.previewUrl,
      mediaPreviewUrl: file.mediaPreviewUrl,
      mediaCoverUrl: file.mediaCoverUrl,
      cover_filepath: file.cover_filepath,
      mediaDurationSec: file.mediaDurationSec,
    }));
}
