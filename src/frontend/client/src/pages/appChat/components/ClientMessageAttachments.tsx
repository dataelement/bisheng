import { AttachmentPreviewUnavailable, canPreviewUploadedAttachment, ConversationAttachments, isAttachmentPreviewUnavailable, useAttachmentObjectUrls } from '@bisheng/chat';
import type { ChatAttachment, ChatMessage } from '@bisheng/chat/core';
import { useCallback, useEffect, useRef, useState } from 'react';
import { getAttachmentUrl } from '~/api/chatApi';
import { getAssistantRuntimeFile, getAssistantRuntimeFileContent } from '~/api/assistantRuntime';
import { showApiError } from '~/api/request';
import FilePreview from '~/pages/knowledge/FilePreview';
import { Modal } from '@bisheng/ui';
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

export function ClientMessageAttachments({ message, conversationId, isGuestMode = false, userUpload = false }: {
    message: ChatMessage; conversationId: string; isGuestMode?: boolean; userUpload?: boolean;
}) {
    const t = useLocalize();
    const warningLabel = (warning: string) => warning === 'format_mismatch' ? t('shared:app_chat.attachment_format_warning') : warning;
    const downloadLabel = t('shared:app_chat.attachment_download_original');
    const [files, setFiles] = useState(message.files);
    const [preview, setPreview] = useState<ChatAttachment | null>(null);
    const getObjectUrl = useAttachmentObjectUrls((file, signal) => getAssistantRuntimeFileContent(file.id!, signal));
    const downloadRuntimeFile = async (file: ChatAttachment) => {
        const url = await getObjectUrl(file);
        const link = document.createElement('a'); link.href = url; link.download = file.name; link.click();
    };
    const handleDownload = async (file: ChatAttachment) => {
        if (!runtimeFile(file)) return downloadFile(resolveUrl(file.url), file.name);
        try {
            await downloadRuntimeFile(await currentFile(file));
        } catch (error) { if (!(error instanceof DOMException && error.name === 'AbortError')) showApiError(error); }
    };
    const latestFiles = useRef(message.files);
    latestFiles.current = message.files;
    const signature = JSON.stringify(message.files.map(file => [file.id, file.url, file.contentHash, file.warning]));
    useEffect(() => {
        let active = true;
        void Promise.all(latestFiles.current.map(async file => {
            if (isGuestMode && runtimeFile(file)) return { ...file, url: '' };
            try { return await currentFile(file); }
            catch { return file; } // Clicking retries metadata and reports the current denial/failure.
        })).then(fresh => { if (active) setFiles(fresh); });
        return () => { active = false; };
    }, [signature, isGuestMode]);
    const getImageUrl = useCallback(async (file: ChatAttachment) => {
        if (runtimeFile(file)) {
            if (isGuestMode) return null;
            const fresh = await currentFile(file);
            return getObjectUrl(fresh);
        }
        return message.kind === 'user' && file.id && conversationId ? getAttachmentUrl(conversationId, file.id) : file.url;
    }, [conversationId, isGuestMode, getObjectUrl, message.kind]);
    const handlePreview = async (file: ChatAttachment) => {
        if (!runtimeFile(file)) {
            if (userUpload) setPreview({ ...file, url: resolveUrl(file.url) });
            else void handleDownload(file);
            return;
        }
        try {
            const fresh = await currentFile(file);
            setFiles(previous => previous.map(item => item.id === fresh.id ? fresh : item));
            if (userUpload && !canPreviewUploadedAttachment(fresh)) {
                await downloadRuntimeFile(fresh);
                return;
            }
            setPreview(isAttachmentPreviewUnavailable(fresh) ? fresh : { ...fresh, url: await getObjectUrl(fresh) });
        } catch (error) { if (!(error instanceof DOMException && error.name === 'AbortError')) showApiError(error); }
    };
    const downloadOnly = preview && isAttachmentPreviewUnavailable(preview);
    const closeInToolbar = Boolean(preview && !downloadOnly && !userUpload);
    return <><ConversationAttachments files={files} services={{ resolveUrl,
        getImageUrl,
        onDownload: handleDownload,
        onPreview: handlePreview,
        canPreview: userUpload ? canPreviewUploadedAttachment : undefined,
        warningLabel,
        renderMedia: file => runtimeFile(file) ? undefined : <MediaAttachmentChip variant="message" file={{ ...file.raw, name: file.name, filename: file.name, filepath: file.url, file_path: file.url }} />,
        labels: { download: downloadLabel, unavailable: t('shared:app_chat.attachment_unavailable'), close: t('shared:app_chat.close'), preview: t('shared:app_chat.file_preview') },
    }} />
        <Modal open={Boolean(preview)} onOpenChange={open => { if (!open) setPreview(null); }}
            size="fullscreen" title={preview?.name} closeLabel={t('shared:app_chat.close')}
            closable={!closeInToolbar} headerClassName={closeInToolbar ? 'sr-only' : undefined}
            bodyClassName="m-0 flex flex-col overflow-hidden p-0">
            {preview && (downloadOnly
                ? <AttachmentPreviewUnavailable notice={preview.warning ? warningLabel(preview.warning) : t('shared:knowledge.preview.unsupported')}
                    downloadLabel={downloadLabel} onDownload={() => void handleDownload(preview)} />
                : <>
                    {preview.warning && <p role="status" className="shrink-0 px-4 py-2 text-body-sm text-warning">{warningLabel(preview.warning)}</p>}
                    <div className="min-h-0 flex-1 overflow-hidden"><FilePreview key={`${preview.id}:${preview.contentHash}`}
                        manageDocumentTitle={false} hideFileName={!closeInToolbar} fileName={preview.name} fileType={preview.name.split('.').pop() ?? ''} fileUrl={preview.url}
                        onClose={closeInToolbar ? () => setPreview(null) : undefined}
                        onDownloadFile={() => void handleDownload(preview)} /></div>
                </>)}
        </Modal>
    </>;
}
