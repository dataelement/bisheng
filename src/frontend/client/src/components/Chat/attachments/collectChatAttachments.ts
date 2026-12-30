import { isChatImage } from '~/common/chatAccept';
import type { ArtifactFile } from '~/components/Linsight/Artifacts/artifactUtils';
import {
  getChatAttachmentFileName,
  getReissuableAttachment,
  resolveChatAttachmentUrl,
} from './chatAttachmentUtils';

type Attachment = Parameters<typeof resolveChatAttachmentUrl>[0] & Parameters<typeof getChatAttachmentFileName>[0] & {
  file_id?: string;
  object_name?: string;
  workspace_file_id?: string;
};

export function toChatArtifact(file: Attachment, conversationId?: string): ArtifactFile | null {
  const url = resolveChatAttachmentUrl(file);
  if (!url) return null;
  const attachment = getReissuableAttachment(file, conversationId);
  const path = file.path || file.file_path;
  const workspacePath = path && /^\/?(?:output|uploads)\/[^?#]+$/.test(path) ? path : undefined;
  return {
    file_id: file.file_id || url,
    file_name: getChatAttachmentFileName(file),
    file_url: url,
    directUrl: url,
    ...(workspacePath ? { file_path: workspacePath } : {}),
    ...(attachment ? { attachment } : {}),
    ...(file.workspace_file_id ? { workspaceFileId: file.workspace_file_id } : {}),
  };
}

export function collectChatAttachments(
  messages: Array<{ files?: Attachment[] | null; conversationId?: string; isCreatedByUser?: boolean }>,
): ArtifactFile[] {
  const files = new Map<string, ArtifactFile>();
  for (const message of messages) {
    for (const attachment of message.files || []) {
      const file = toChatArtifact(attachment, message.conversationId);
      if (!file) continue;
      if (message.isCreatedByUser && isChatImage(file.file_name)) {
        // A later user turn can reuse an answer. Renew its preview without
        // making that answer appear in the picker as an original upload.
        const previous = files.get(file.file_id);
        if (previous?.file_path) file.file_path ??= previous.file_path;
        if ((!previous || previous.source === 'upload') && !attachment.object_name?.includes('/answers/')) {
          file.source = 'upload';
          file.previewAsImage = true;
        }
      }
      files.set(file.file_id, file);
    }
  }
  return [...files.values()];
}
