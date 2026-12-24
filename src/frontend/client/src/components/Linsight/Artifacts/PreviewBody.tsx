import { isApiError } from '@bisheng/api-client';
import { showApiError } from '~/api/request';
/**
 * F035: shared file-preview body — resolves the artifact source (text / image)
 * and renders it (markdown / plain text / image / "download to view" fallback).
 * Used by both the legacy drawer (FilePreviewPanel) and the inline WorkspacePanel
 * so the two surfaces render identical content.
 */
import { Colored, Outlined } from 'bisheng-icons';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { ChatCitation } from '~/api/chatApi';
import type { CitationDocumentPreviewState } from '~/components/Chat/Messages/Content/CitationDocumentPreviewDrawer';
import { NotificationSeverity } from '~/common';
import { ClientChatMarkdown } from '~/pages/appChat/components/ClientChatMarkdown';
import { MarkdownImage } from '~/components/Chat/Messages/Content/LegacyMarkdownImages';
import { renderDeliverableLink } from './DeliverableLink';
import FilePreview from '~/pages/knowledge/FilePreview';
import { Button } from '~/components/ui';
import { LoadingIcon } from '~/components/ui/icon/Loading';
import { useLocalize } from '~/hooks';
import '~/markdown.css';
import { useToastContext } from '~/Providers';
import {
    type ArtifactFile,
    type PreviewKind,
    artifactVersionId,
    downloadArtifactFile,
    getArtifactPreviewKind,
    getFileExtension,
    isAbsoluteImageSrc,
    matchArtifactByRelPath,
    resolveArtifactFileUrl,
    resolveArtifactUrl,
    resolveDeliverableLink,
    stripEmptyHtmlPlaceholders,
} from './artifactUtils';
import { MarkdownOutline } from './MarkdownOutline';
import { useSlidesPreview } from './useSlidesPreview';

// Placeholder icons (bisheng-icons) for the "can't preview" fallback, by extension.
// Prefer the Colored variant; types without one (pdf / image / unknown) fall back
// to a 20px Outlined icon (rendered inside an invisible 80×80 box so the footprint
// matches the colored icons).
const COLORED_FILE_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
    doc: Colored.FileDoc,
    docx: Colored.FileDoc,
    xls: Colored.FileXls,
    xlsx: Colored.FileXls,
    ppt: Colored.FilePptx,
    pptx: Colored.FilePptx,
    csv: Colored.FileCsv,
    md: Colored.FileMd,
    txt: Colored.FileTxt,
};
const OUTLINED_FILE_ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
    pdf: Outlined.FilePdf,
    png: Outlined.FileImage,
    jpg: Outlined.FileImage,
    jpeg: Outlined.FileImage,
    gif: Outlined.FileImage,
    webp: Outlined.FileImage,
    bmp: Outlined.FileImage,
};

// Module-level cache of resolved previews. Toggling fullscreen remounts a second
// WorkspacePanel instance, which would otherwise re-fetch and flash a spinner every
// time. Artifacts are immutable per version, so versionId+url is a safe key — a hit
// lets the new instance render instantly with no spinner and no network round-trip.
const previewCache = new Map<string, { text?: string; imageUrl?: string; resolvedUrl?: string }>();
const previewCacheKey = (file: ArtifactFile, versionId: string) => `${artifactVersionId(file, versionId)}::${file.file_url}`;
// Kinds this hook does not load: nothing to fetch ('unsupported'), or loaded by a
// dedicated hook ('slides' → useSlidesPreview, which polls the pptx→pdf conversion).
const SELF_LOADING_KINDS: PreviewKind[] = ['unsupported', 'slides'];

/** Resolve + load the preview source (text content or same-origin image url). */
export function usePreviewSource(file: ArtifactFile | null, versionId: string) {
    const cached = file ? previewCache.get(previewCacheKey(file, versionId)) : undefined;
    // Seed from cache so the first paint already shows content; only show the spinner
    // when there's a renderable file we haven't fetched yet.
    const [loading, setLoading] = useState(
        !!file && !cached && !SELF_LOADING_KINDS.includes(getArtifactPreviewKind(file)),
    );
    const [error, setError] = useState(false);
    const [text, setText] = useState(cached?.text ?? '');
    const [imageUrl, setImageUrl] = useState(cached?.imageUrl ?? '');
    // For 'document' kind we only resolve the share url and hand it to FilePreview,
    // which fetches/parses the bytes itself (pdfjs / mammoth / xlsx).
    const [resolvedUrl, setResolvedUrl] = useState(cached?.resolvedUrl ?? '');

    useEffect(() => {
        setError(false);
        if (!file) {
            setText('');
            setImageUrl('');
            setResolvedUrl('');
            setLoading(false);
            return undefined;
        }
        const kind = getArtifactPreviewKind(file);
        if (SELF_LOADING_KINDS.includes(kind)) {
            setText('');
            setImageUrl('');
            setResolvedUrl('');
            setLoading(false);
            return undefined;
        }

        const key = previewCacheKey(file, versionId);
        const hit = previewCache.get(key);
        if (hit) {
            // Already fetched — render immediately, no spinner, no refetch.
            setText(hit.text ?? '');
            setImageUrl(hit.imageUrl ?? '');
            setResolvedUrl(hit.resolvedUrl ?? '');
            setLoading(false);
            return undefined;
        }

        let cancelled = false;
        setText('');
        setImageUrl('');
        setResolvedUrl('');
        setLoading(true);
        (async () => {
            try {
                const url = await resolveArtifactFileUrl(file, versionId);
                if (cancelled) return;
                if (kind === 'image') {
                    previewCache.set(key, { imageUrl: url });
                    setImageUrl(url);
                } else if (kind === 'document') {
                    // Resolve only — FilePreview's viewers fetch the bytes themselves.
                    previewCache.set(key, { resolvedUrl: url });
                    setResolvedUrl(url);
                } else {
                    const response = await fetch(url);
                    if (!response.ok) throw new Error(`HTTP ${response.status}`);
                    const content = await response.text();
                    if (cancelled) return;
                    previewCache.set(key, { text: content });
                    setText(content);
                }
            } catch (e) {
                console.error('artifact preview failed:', e);
                if (!cancelled) setError(true);
            } finally {
                if (!cancelled) setLoading(false);
            }
        })();
        return () => {
            cancelled = true;
        };
    }, [file, versionId]);

    return { loading, error, text, imageUrl, resolvedUrl };
}

interface PreviewBodyProps {
    showSource?: boolean;
    file: ArtifactFile;
    versionId: string;
    /**
     * The full session artifact list. Used ONLY to resolve relative image
     * references (`![](charts/x.png)`) inside a markdown deliverable back to their
     * real workspace object: each deliverable image carries a resolvable file_url.
     * Absent at legacy call sites → relative images simply don't resolve (the prior
     * broken-image behaviour), everything else is unaffected.
     */
    fileList?: ArtifactFile[];
    /** Switch preview to another deliverable when a markdown link is clicked. */
    onArtifactPreview?: (file: ArtifactFile) => void;
    /** Sources actually cited in the report — same payload as output_result.citations */
    citations?: ChatCitation[] | null;
    /** F074: open a cited document beside the report instead of in a floating drawer. */
    onOpenSource?: (preview: CitationDocumentPreviewState) => void;
    messageId?: string;
}

export function PreviewBody({ file, versionId, fileList, onArtifactPreview, citations, messageId, onOpenSource, showSource = false }: PreviewBodyProps) {
    const localize = useLocalize();
    const { showToast } = useToastContext();
    const { loading, error, text, imageUrl, resolvedUrl } = usePreviewSource(file, versionId);
    const kind = getArtifactPreviewKind(file);
    const slides = useSlidesPreview(file, versionId);
    const failed = error || (kind === 'slides' && slides.state === 'failed');
    // The rendered markdown container — MarkdownOutline reads its headings back
    // out of the DOM (rehype-slug has already stamped the anchor ids).
    const markdownRef = useRef<HTMLDivElement>(null);

    // Resolve a relative image ref inside a markdown deliverable to a real presigned
    // URL by matching it against the session file list (see matchArtifactByRelPath).
    // fileList / versionId are read through refs so resolveImageSrc stays a STABLE
    // identity even when the parent passes a fresh `fileList` array each render
    // (otherwise MarkdownImage's effect would re-run and re-resolve every render).
    const fileListRef = useRef(fileList);
    fileListRef.current = fileList;
    const versionIdRef = useRef(versionId);
    versionIdRef.current = versionId;
    // Cache successful resolutions only, keyed by version::src. Misses are NOT
    // cached so a ref that isn't in the list yet retries once it arrives (live run).
    const imageUrlCacheRef = useRef<Map<string, string>>(new Map());
    const resolveImageSrc = useCallback(async (src: string): Promise<string | null> => {
        if (!src || isAbsoluteImageSrc(src)) return null;
        const vid = versionIdRef.current;
        const key = `${vid}::${src}`;
        const hit = imageUrlCacheRef.current.get(key);
        if (hit) return hit;
        const entry = matchArtifactByRelPath(fileListRef.current, src);
        if (!entry) return null;
        try {
            const url = await resolveArtifactUrl(entry.file_url, artifactVersionId(entry, vid));
            imageUrlCacheRef.current.set(key, url);
            return url;
        } catch (e) {
            console.error('linsight image resolve failed:', src, e);
            return null;
        }
    }, []);

    const renderImage = useCallback(
        (image: { src?: string; alt?: string; title?: string }) => <MarkdownImage {...image} resolveImageSrc={resolveImageSrc} />,
        [resolveImageSrc],
    );

    const renderLink = useMemo(
        () => onArtifactPreview
            ? (href: string, children: ReactNode) =>
                renderDeliverableLink(href, children, (target) => resolveDeliverableLink(fileListRef.current, target), onArtifactPreview)
            : undefined,
        [onArtifactPreview],
    );

    // Strip empty raw-HTML placeholder boxes (comment/figure scaffolding meant for
    // the derived HTML/PDF) so they don't leak as literal text in the md preview.
    const markdownText = useMemo(() => stripEmptyHtmlPlaceholders(text), [text]);

    const handleDownloadToView = async () => {
        try {
            await downloadArtifactFile(file, versionId);
        } catch (e) {
            console.error('artifact download failed:', e);
            if (isApiError(e)) showApiError(e);
            else showToast?.({ message: localize('com_linsight_download_failed'), severity: NotificationSeverity.WARNING });
        }
    };

    if (kind === 'unsupported' || failed) {
        // not inline-renderable (docx / pdf / xlsx …) or load failure → download hint
        const ext = (getFileExtension(file.file_name) || '').toLowerCase();
        const ColoredIcon = COLORED_FILE_ICONS[ext];
        const OutlinedIcon = OUTLINED_FILE_ICONS[ext] ?? Outlined.File;
        return (
            <div className="flex h-full flex-col items-center justify-center gap-2 p-6">
                {ColoredIcon ? (
                    <ColoredIcon className="h-20 w-20" />
                ) : (
                    // No colored variant: 20px outlined icon centered in an invisible
                    // 80×80 box so the footprint matches the colored icons above.
                    <div className="flex h-20 w-20 items-center justify-center">
                        <OutlinedIcon className="size-5" />
                    </div>
                )}
                <div className="max-w-[80%] truncate text-base font-medium text-gray-900">{file.file_name}</div>
                <div className="mb-2 text-sm text-gray-500">
                    {failed ? localize('com_linsight_preview_load_failed') : localize('com_linsight_preview_unsupported')}
                </div>
                <Button variant="outline" size="sm" onClick={handleDownloadToView} className="h-8 rounded-md px-4">
                    {localize('com_linsight_download_to_view')}
                </Button>
            </div>
        );
    }
    if (kind === 'slides') {
        if (slides.state !== 'ready') {
            return (
                <div className="flex h-full flex-1 flex-col items-center justify-center gap-3">
                    <LoadingIcon branded={false} className="size-20 text-primary" />
                    <div className="text-sm text-gray-500">{localize('com_linsight_preview_slides_generating')}</div>
                </div>
            );
        }
        // The backend hands back a PDF of the deck; FilePreview routes pptx to its PDF viewer.
        return (
            <div className="flex h-full flex-col">
                <div className="shrink-0 border-b border-gray-100 px-4 py-2 text-xs text-gray-500">
                    {localize('com_linsight_preview_slides_notice')}
                </div>
                <div className="min-h-0 flex-1">
                    <FilePreview fileName={file.file_name} fileType="pptx" fileUrl={slides.url} compactMode />
                </div>
            </div>
        );
    }
    if (loading) {
        return (
            <div className="bs-loading-delay flex h-full flex-1 items-center justify-center">
                <LoadingIcon className="size-10 text-primary" />
            </div>
        );
    }
    if (showSource && (kind === 'markdown' || kind === 'text')) {
        return <pre className="whitespace-pre-wrap break-words p-6 font-mono text-body-sm text-text-1">{text}</pre>;
    }
    if (kind === 'image') {
        return (
            <div className="flex h-full items-center justify-center p-4">
                <img className="max-h-full max-w-full object-contain" src={imageUrl} alt={file.file_name} />
            </div>
        );
    }
    if (kind === 'document') {
        // docx / pdf / xls / xlsx / csv → reuse the shared knowledge-space viewer.
        // The host owns document identity and download; retain viewer zoom and pagination.
        return (
            <FilePreview
                fileName={file.file_name}
                fileType={getFileExtension(file.file_name)}
                fileUrl={resolvedUrl}
                hideSidebar
                hideHeaderDownload
                manageDocumentTitle={false}
            />
        );
    }
    if (kind === 'markdown') {
        // `group/mk` wakes the outline ticks while the pointer is over the
        // document; the outline pins itself to the scrollport via sticky, so the
        // panels above don't need to know it exists.
        return (
            <div className="group/mk relative">
                <MarkdownOutline contentRef={markdownRef} contentKey={markdownText} />
                <div ref={markdownRef} className="bs-mkdown p-8">
                    <ClientChatMarkdown
                        content={markdownText}
                        readOnly={false}
                        citations={citations}
                        messageId={messageId}
                        renderImage={renderImage}
                        renderLink={renderLink}
                        onOpenSourcePreview={onOpenSource}
                    />
                </div>
            </div>
        );
    }
    // plain text
    return <pre className="whitespace-pre-wrap break-words p-6 text-sm text-gray-800">{text}</pre>;
}
