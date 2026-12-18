import { AttachmentPreviewUnavailable, canPreviewUploadedAttachment, ConversationAttachments, isAttachmentPreviewUnavailable, useAttachmentObjectUrls } from '@bisheng/chat';
import type { ChatAttachment } from '@bisheng/chat/core';
import { ExcelPreview } from '@bisheng/file-viewers';
import { Modal } from '@bisheng/ui';
import { FilePreviewToolbar } from '@bisheng/file-viewers/toolbar';
import { getViewerType, supportsZoom } from '@bisheng/file-viewers/formats';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getAssistantRuntimeFile, getAssistantRuntimeFileContent } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { downloadFile } from '@/util/utils';
import { checkSassUrl } from '@/components/bs-comp/FileView';
import { PlatformPdfPreview } from '@/components/bs-comp/preview/PlatformPdfPreview';
import { PlatformDocxPreview, PlatformImagePreview, PlatformTextPreview } from '@/components/bs-comp/preview/DocumentPreview';

function isRuntimeFile(file: ChatAttachment) { return Boolean(file.id && String(file.raw.file_url ?? file.url).includes('/assistant/runtime/files/')); }
async function currentFile(file: ChatAttachment): Promise<ChatAttachment> {
    if (!isRuntimeFile(file) || !file.id) return file;
    const metadata = await getAssistantRuntimeFile(file.id);
    return { ...file, name: metadata.file_name, url: metadata.file_url, contentHash: metadata.content_hash, warning: metadata.warning || undefined };
}

export function AssistantRuntimeAttachments({ files, userUpload = false }: { files: ChatAttachment[]; userUpload?: boolean }) {
    const { t } = useTranslation(['bs', 'shared']);
    const warningLabel = (warning: string) => warning === 'format_mismatch' ? t('shared:app_chat.attachment_format_warning') : warning;
    const downloadLabel = t('shared:app_chat.attachment_download_original');
    const unsupportedNotice = t('shared:knowledge.preview.unsupported');
    const [current, setCurrent] = useState(files);
    const [zoomLevel, setZoomLevel] = useState(100);
    const [preview, setPreview] = useState<ChatAttachment | null>(null);
    const getObjectUrl = useAttachmentObjectUrls((file, signal) => getAssistantRuntimeFileContent(file.id!, signal));
    const getImageUrl = useCallback(async (file: ChatAttachment) => isRuntimeFile(file) ? getObjectUrl(await currentFile(file)) : file.url, [getObjectUrl]);
    const downloadRuntimeFile = async (file: ChatAttachment) => {
        const url = await getObjectUrl(file);
        const link = document.createElement('a'); link.href = url; link.download = file.name; link.click();
    };
    const handleDownload = async (file: ChatAttachment) => {
        if (!isRuntimeFile(file)) return downloadFile(checkSassUrl(file.url), file.name);
        try {
            await downloadRuntimeFile(await currentFile(file));
        } catch (error) { if (!(error instanceof DOMException && error.name === 'AbortError')) showApiError(error); }
    };
    const latestFiles = useRef(files);
    latestFiles.current = files;
    const signature = JSON.stringify(files.map(file => [file.id, file.url, file.contentHash, file.warning]));
    useEffect(() => {
        let active = true;
        setCurrent(latestFiles.current);
        void Promise.all(latestFiles.current.map(async file => {
            try { return await currentFile(file); }
            catch { return file; } // Clicking retries metadata and reports the current denial/failure.
        })).then(fresh => { if (active) setCurrent(fresh); });
        return () => { active = false; };
    }, [signature]);
    const handlePreview = async (file: ChatAttachment) => {
        if (!isRuntimeFile(file)) {
            if (userUpload) {
                setZoomLevel(100);
                setPreview({ ...file, url: checkSassUrl(file.url) });
            } else void handleDownload(file);
            return;
        }
        try {
            const fresh = await currentFile(file);
            setCurrent(previous => previous.map(item => item.id === fresh.id ? fresh : item));
            if (userUpload && !canPreviewUploadedAttachment(fresh)) {
                await downloadRuntimeFile(fresh);
                return;
            }
            setZoomLevel(100);
            setPreview(isAttachmentPreviewUnavailable(fresh) ? fresh : { ...fresh, url: await getObjectUrl(fresh) });
        } catch (error) { if (!(error instanceof DOMException && error.name === 'AbortError')) showApiError(error); }
    };
    const extension = preview?.name.split('.').pop()?.toLowerCase();
    const url = preview?.url ?? '';
    const downloadOnly = preview && isAttachmentPreviewUnavailable(preview);
    const closeInToolbar = Boolean(preview && !downloadOnly && !userUpload);
    let content;
    if (extension === 'pdf') content = <PlatformPdfPreview fileUrl={url} zoomLevel={zoomLevel} />;
    else if (extension === 'docx') content = <PlatformDocxPreview filePath={url} zoomLevel={zoomLevel} />;
    else if (['xls', 'xlsx', 'csv'].includes(extension ?? '')) content = <div className="h-full origin-top" style={{ zoom: zoomLevel / 100 }}><ExcelPreview filePath={url} fileExt={extension} /></div>;
    else if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'].includes(extension ?? '')) content = <PlatformImagePreview filePath={url} zoomLevel={zoomLevel} />;
    else if (['txt', 'md', 'html'].includes(extension ?? '')) content = <PlatformTextPreview zoomLevel={zoomLevel} filePath={url} markdown={extension === 'md'} html={extension === 'html'} />;
    else content = <p className="text-body text-text-3">{unsupportedNotice}</p>;
    return <>
        <ConversationAttachments files={current} services={{ resolveUrl: checkSassUrl, getImageUrl, onPreview: handlePreview,
            canPreview: userUpload ? canPreviewUploadedAttachment : undefined,
            onDownload: handleDownload, warningLabel,
            labels: { download: downloadLabel, unavailable: t('shared:app_chat.attachment_unavailable'), close: t('shared:app_chat.close'), preview: t('shared:app_chat.file_preview') } }} />
        <Modal open={Boolean(preview)} onOpenChange={open => { if (!open) setPreview(null); }}
            size="fullscreen" title={preview?.name} closeLabel={t('shared:app_chat.close')}
            closable={!closeInToolbar} headerClassName={closeInToolbar ? 'sr-only' : undefined}
            bodyClassName="m-0 flex flex-col overflow-hidden p-0">
            {!downloadOnly && <FilePreviewToolbar fileName={preview?.name ?? ''} hideFileName={!closeInToolbar} zoomLevel={zoomLevel}
                showZoom={supportsZoom(getViewerType(extension ?? ''))}
                onZoomIn={() => setZoomLevel(value => Math.min(500, value + 25))}
                onZoomOut={() => setZoomLevel(value => Math.max(25, value - 25))}
                onClose={closeInToolbar ? () => setPreview(null) : undefined}
                onDownload={preview ? () => void handleDownload(preview) : undefined} />}
            <div key={`${preview?.id}:${preview?.contentHash}`} className="min-h-0 flex-1 overflow-auto bg-fill-1">{preview && (downloadOnly
                ? <AttachmentPreviewUnavailable notice={preview.warning ? warningLabel(preview.warning) : unsupportedNotice}
                    downloadLabel={downloadLabel} onDownload={() => void handleDownload(preview)} />
                : <>{preview.warning && <p role="status" className="px-4 py-2 text-body-sm text-warning">{warningLabel(preview.warning)}</p>}{content}</>)}</div>
        </Modal>
    </>;
}
