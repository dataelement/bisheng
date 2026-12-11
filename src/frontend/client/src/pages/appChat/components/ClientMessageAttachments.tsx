import { ConversationAttachments } from '@bisheng/chat';
import type { ChatAttachment, ChatMessage } from '@bisheng/chat/core';
import { useCallback, useEffect, useRef, useState } from 'react';
import { getAttachmentUrl } from '~/api/chatApi';
import { getAssistantRuntimeFile } from '~/api/assistantRuntime';
import { showApiError } from '~/api/request';
import FilePreview from '~/pages/knowledge/FilePreview';
import { Dialog, DialogContent, DialogTitle } from '~/components/ui/Dialog';
import { MediaAttachmentChip } from '~/components/Chat/attachments/MediaAttachmentChip';
import { useLocalize } from '~/hooks';
import { resolveKnowledgePreviewUrl } from '~/pages/knowledge/FilePreview/previewUrlUtils';
import { downloadFile } from '~/utils';
const resolveUrl = (url: string) => resolveKnowledgePreviewUrl(url) ?? url;
const runtimeFile = (file: ChatAttachment) => Boolean(file.id && String(file.raw.file_url ?? file.url).includes('/assistant/runtime/files/'));
async function currentFile(file: ChatAttachment): Promise<ChatAttachment> {
    if (!runtimeFile(file) || !file.id) return file;
    const fresh = await getAssistantRuntimeFile(file.id);
    return { ...file, name: fresh.file_name, url: fresh.file_url, contentHash: fresh.content_hash, warning: fresh.warning || undefined };
}

export function ClientMessageAttachments({ message, conversationId, isGuestMode = false }: { message: ChatMessage; conversationId: string; isGuestMode?: boolean }) {
    const t = useLocalize();
    const warningLabel = (warning?: string) => warning === 'format_mismatch' ? t('shared:app_chat.attachment_format_warning') : warning;
    const [files, setFiles] = useState(message.files);
    const [preview, setPreview] = useState<ChatAttachment | null>(null);
    const latestFiles = useRef(message.files);
    latestFiles.current = message.files;
    const signature = JSON.stringify(message.files.map(file => [file.id, file.url, file.contentHash, file.warning]));
    useEffect(() => {
        let active = true;
        void Promise.all(latestFiles.current.map(async file => {
            if (isGuestMode && runtimeFile(file)) return { ...file, url: '' };
            try { return await currentFile(file); }
            catch { return { ...file, url: '' }; }
        })).then(fresh => { if (active) setFiles(fresh); });
        return () => { active = false; };
    }, [signature, isGuestMode]);
    const getImageUrl = useCallback(async (file: ChatAttachment) => {
        if (runtimeFile(file)) {
            if (isGuestMode) return null;
            const fresh = await currentFile(file);
            return `${fresh.url}?content_hash=${encodeURIComponent(fresh.contentHash ?? '')}`;
        }
        return file.id && conversationId ? getAttachmentUrl(conversationId, file.id) : file.url;
    }, [conversationId, isGuestMode]);
    const handlePreview = async (file: ChatAttachment) => {
        if (!runtimeFile(file)) { downloadFile(resolveUrl(file.url), file.name); return; }
        try {
            const fresh = await currentFile(file);
            setFiles(previous => previous.map(item => item.id === fresh.id ? fresh : item));
            setPreview(fresh);
        } catch (error) { showApiError(error); }
    };
    const url = preview ? `${resolveUrl(preview.url)}?content_hash=${encodeURIComponent(preview.contentHash ?? '')}` : '';
    return <><ConversationAttachments files={files.map(file => ({ ...file, warning: warningLabel(file.warning) }))} services={{ resolveUrl,
        getImageUrl: message.kind === 'user' ? getImageUrl : undefined,
        onDownload: file => downloadFile(resolveUrl(file.url), file.name),
        onPreview: handlePreview,
        renderMedia: file => <MediaAttachmentChip variant="message" file={{ ...file.raw, name: file.name, filename: file.name, filepath: file.url, file_path: file.url }} />,
        labels: { download: t('shared:app_chat.attachment_download'), unavailable: t('shared:app_chat.attachment_unavailable'), close: t('shared:app_chat.close'), preview: t('shared:app_chat.image_preview') },
    }} />
        <Dialog open={Boolean(preview)} onOpenChange={open => { if (!open) setPreview(null); }}>
            <DialogContent className="flex h-[80vh] max-w-[80vw] flex-col">
                <DialogTitle>{preview?.name}</DialogTitle>
                {preview?.warning && <p role="status" className="text-body-sm text-warning">{warningLabel(preview.warning)}</p>}
                <div className="min-h-0 flex-1 overflow-auto">{preview && <FilePreview key={`${preview.id}:${preview.contentHash}`} manageDocumentTitle={false} compactMode fileName={preview.name} fileType={preview.name.split('.').pop() ?? ''} fileUrl={url} />}</div>
            </DialogContent>
        </Dialog>
    </>;
}
