import { ConversationAttachments, useAttachmentObjectUrls } from '@bisheng/chat';
import type { ChatAttachment } from '@bisheng/chat/core';
import { ExcelPreview } from '@bisheng/file-viewers';
import { Button } from '@bisheng/ui';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/bs-ui/sheet';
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

export function AssistantRuntimeAttachments({ files }: { files: ChatAttachment[] }) {
    const { t } = useTranslation(['bs', 'shared']);
    const warningLabel = (warning?: string) => warning === 'format_mismatch' ? t('shared:app_chat.attachment_format_warning') : warning;
    const [current, setCurrent] = useState(files);
    const [preview, setPreview] = useState<ChatAttachment | null>(null);
    const getObjectUrl = useAttachmentObjectUrls((file, signal) => getAssistantRuntimeFileContent(file.id!, signal));
    const getImageUrl = useCallback(async (file: ChatAttachment) => isRuntimeFile(file) ? getObjectUrl(await currentFile(file)) : file.url, [getObjectUrl]);
    const handleDownload = async (file: ChatAttachment) => {
        if (!isRuntimeFile(file)) return downloadFile(checkSassUrl(file.url), file.name);
        try {
            const url = await getObjectUrl(await currentFile(file));
            const link = document.createElement('a'); link.href = url; link.download = file.name; link.click();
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
        if (!isRuntimeFile(file)) { downloadFile(checkSassUrl(file.url), file.name); return; }
        try {
            const fresh = await currentFile(file);
            setCurrent(previous => previous.map(item => item.id === fresh.id ? fresh : item));
            const url = await getObjectUrl(fresh);
            setPreview({ ...fresh, url });
        } catch (error) { if (!(error instanceof DOMException && error.name === 'AbortError')) showApiError(error); }
    };
    const extension = preview?.name.split('.').pop()?.toLowerCase();
    const url = preview?.url ?? '';
    let content;
    if (extension === 'pdf') content = <PlatformPdfPreview fileUrl={url} />;
    else if (extension === 'docx') content = <PlatformDocxPreview filePath={url} />;
    else if (['xls', 'xlsx'].includes(extension ?? '')) content = <ExcelPreview filePath={url} fileExt={extension} />;
    else if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'].includes(extension ?? '')) content = <PlatformImagePreview filePath={url} />;
    else if (['txt', 'md', 'html'].includes(extension ?? '')) content = <PlatformTextPreview filePath={url} markdown={extension === 'md'} html={extension === 'html'} />;
    else content = <p className="text-body text-text-3">{t('shared:filePreview.unsupported')}</p>;
    return <>
        <ConversationAttachments files={current.map(file => ({ ...file, warning: warningLabel(file.warning) }))} services={{ resolveUrl: checkSassUrl, getImageUrl, onPreview: handlePreview,
            onDownload: handleDownload,
            labels: { download: t('shared:app_chat.attachment_download'), unavailable: t('shared:app_chat.attachment_unavailable'), close: t('shared:app_chat.close'), preview: t('shared:app_chat.file_preview') } }} />
        <Sheet open={Boolean(preview)} onOpenChange={open => { if (!open) setPreview(null); }}>
            <SheetContent className="sm:max-w-[80vw] flex flex-col">
                <SheetHeader><SheetTitle>{preview?.name}</SheetTitle></SheetHeader>
                {preview?.warning && <p role="status" className="text-body-sm text-warning">{warningLabel(preview.warning)}</p>}
                {preview && <Button variant="outlined" color="default" onClick={() => void handleDownload(preview)}>{t('shared:app_chat.attachment_download')}</Button>}
                <div key={`${preview?.id}:${preview?.contentHash}`} className="min-h-0 flex-1 overflow-auto">{preview && content}</div>
            </SheetContent>
        </Sheet>
    </>;
}
