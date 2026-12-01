/**
 * FilePreviewPage — business page for file preview.
 * Renders the file preview with a bottom-anchored AI dock (mirrors the knowledge
 * space dock pattern). This is the route-level component; FilePreview itself is
 * a reusable, decoupled component.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Outlined } from "bisheng-icons";
import { getFileDownloadApi, getFilePreviewApi } from "~/api/knowledge";
import { getMyResourcePermissions } from "~/api/permission";
import type { KnowledgeFilePreview } from "~/api/knowledge";
import { FileAiDock } from "~/pages/Subscription/AiChat/FileAiDock";
import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import FilePreview from "./index";
import { RichKnowledgePreview } from "./RichKnowledgePreview";
import { resolveKnowledgePreviewUrl } from "./previewUrlUtils";
import { useAuthContext, useLocalize } from "~/hooks";

/**
 * Extract file extension from a URL path, ignoring query parameters.
 * e.g. "/bisheng/preview/84296.html?X-Amz-Algorithm=..." → "html"
 */
function extractExtFromUrl(url: string, fallback: string): string {
    try {
        // Strip query string and hash
        const pathOnly = url.split('?')[0].split('#')[0];
        const lastSegment = pathOnly.split('/').pop() || '';
        const dotIndex = lastSegment.lastIndexOf('.');
        if (dotIndex >= 0 && dotIndex < lastSegment.length - 1) {
            return lastSegment.substring(dotIndex + 1).toLowerCase();
        }
    } catch {
        // Parsing failed, use fallback
    }
    return fallback;
}

const EMBEDDED_REQUEST_OPTIONS = { skip403Redirect: true, showError: false };

/** The mobile app has no browser chrome on this page. A phone browser keeps its own back control. */
function KnowledgeFilePreviewHostBack({ spaceId }: { spaceId: string }) {
    const localize = useLocalize();
    const navigate = useNavigate();
    const hostRequestsBack =
        useClientEnvironment().capabilities?.hasHostBackButton === true;
    if (!hostRequestsBack) return null;
    const handleBack = () => {
        if (window.history.length > 1) {
            window.history.back();
            return;
        }
        const host = window.BishengMobile;
        if (host && typeof host.postMessage === "function") {
            host.postMessage(JSON.stringify({ type: "close" }));
            return;
        }
        navigate(spaceId ? `/knowledge/space/${encodeURIComponent(spaceId)}` : "/knowledge");
    };
    return (
        <button
            type="button"
            aria-label={localize("com_ui_go_back")}
            onClick={handleBack}
            className="fixed left-4 top-[calc(env(safe-area-inset-top,0px)+12px)] z-10 inline-flex size-9 items-center justify-center rounded-xl border border-black/5 bg-bg-page/70 text-[#212121] shadow-[0_2px_8px_rgba(0,0,0,0.06)] transition-colors hover:bg-bg-page/85"
        >
            <Outlined.ArrowLeft className="size-5" />
        </button>
    );
}

const AUDIO_EXTENSIONS = new Set(["mp3", "wav", "m4a", "aac", "flac", "ogg"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "avi", "mkv", "webm"]);

function isRichPreviewData(data: KnowledgeFilePreview | null): boolean {
    if (!data) return false;
    const ext = extractExtFromUrl(data.original_url || data.preview_url || "", "");
    return (
        data.file_source === "web_link"
        || data.file_source === "audio_transcript"
        || data.file_source === "video_transcript"
        || data.media_kind === "audio"
        || data.media_kind === "video"
        || AUDIO_EXTENSIONS.has(ext)
        || VIDEO_EXTENSIONS.has(ext)
    );
}

interface KnowledgeFileReaderProps {
    fileId?: string;
    spaceId: string;
    fileName: string;
    embedded?: "desktop" | "mobile-app";
}

export default function FilePreviewPage() {
    const localize = useLocalize();
    const { fileId } = useParams<{ fileId: string }>();
    const [searchParams] = useSearchParams();
    const fileName = searchParams.get("name") || localize("com_knowledge.unknown_file");
    const spaceId = searchParams.get("spaceId") || "";
    return <KnowledgeFileReader fileId={fileId} fileName={fileName} spaceId={spaceId} />;
}

export function KnowledgeFileReader(props: KnowledgeFileReaderProps) {
    const { user } = useAuthContext();
    const identity = JSON.stringify([user?.id, user?.role, user?.tenant_id]);
    // Embedded readers start a fresh session when the account or file changes.
    const key = props.embedded ? JSON.stringify([identity, props.spaceId, props.fileId]) : undefined;
    return <KnowledgeFileReaderSession key={key} identity={identity} {...props} />;
}

function KnowledgeFileReaderSession({
    fileId, spaceId, fileName, embedded, identity,
}: KnowledgeFileReaderProps & { identity: string }) {
    const localize = useLocalize();
    const [permissionRevision, setPermissionRevision] = useState(0);
    const permissionTarget = useMemo(() => ({ fileId, spaceId, identity, permissionRevision }),
        [fileId, spaceId, identity, permissionRevision]);
    const currentTarget = useRef<typeof permissionTarget | null>(permissionTarget);
    currentTarget.current = permissionTarget;
    useEffect(() => {
        currentTarget.current = permissionTarget;
        return () => {
            if (currentTarget.current === permissionTarget) currentTarget.current = null;
        };
    }, [permissionTarget]);

    // Fetch real preview URL via API
    const [fileUrl, setFileUrl] = useState<string>("");
    const [fileType, setFileType] = useState<string>("pdf");
    const [previewData, setPreviewData] = useState<KnowledgeFilePreview | null>(null);
    const [loading, setLoading] = useState(true);
    const [conversionFailed, setConversionFailed] = useState(false);
    const [downloadPermission, setDownloadPermission] = useState<{ target: typeof permissionTarget; allowed: boolean } | null>(null);
    const canDownload = downloadPermission?.target === permissionTarget && downloadPermission.allowed;
    useEffect(() => {
        const refresh = () => setPermissionRevision(value => value + 1);
        window.addEventListener("focus", refresh);
        return () => window.removeEventListener("focus", refresh);
    }, []);
    useEffect(() => {
        if (!fileId || !spaceId) return;
        let cancelled = false;
        const controller = new AbortController();
        getMyResourcePermissions("knowledge_file", fileId, { signal: controller.signal })
            .then((summary) => {
                if (!cancelled) setDownloadPermission({ target: permissionTarget, allowed: summary.actions.includes("download") });
            })
            .catch(() => {
                if (!cancelled) setDownloadPermission({ target: permissionTarget, allowed: false });
            });
        return () => {
            cancelled = true;
            controller.abort();
        };
    }, [fileId, spaceId, permissionTarget]);

    useEffect(() => {
        if (!fileId || !spaceId) { setLoading(false); return; }
        let cancelled = false;
        setLoading(true);
        setConversionFailed(false);
        setPreviewData(null);
        const request = embedded
            ? getFilePreviewApi(spaceId, fileId, EMBEDDED_REQUEST_OPTIONS)
            : getFilePreviewApi(spaceId, fileId);
        request
            .then((data) => {
                if (cancelled) return;
                const resolvedPreview = {
                    ...data,
                    original_url: resolveKnowledgePreviewUrl(data.original_url),
                    preview_url: resolveKnowledgePreviewUrl(data.preview_url),
                    html_preview_url: resolveKnowledgePreviewUrl(data.html_preview_url),
                };
                setPreviewData(resolvedPreview);

                if (isRichPreviewData(data)) {
                    const richUrl = resolvedPreview.preview_url || resolvedPreview.html_preview_url || resolvedPreview.original_url;
                    setFileUrl(richUrl);
                    setFileType(data.file_source === "web_link" ? "html" : extractExtFromUrl(data.original_url, "md"));
                    return;
                }

                // Prefer preview_url, fallback to original_url
                const chosenUrl = data.preview_url || data.original_url;
                if (!chosenUrl) {
                    setFileUrl("");
                    return;
                }

                const ext = extractExtFromUrl(chosenUrl, "pdf");

                // If backend didn't produce a preview_url and the original is ppt/pptx,
                // the raw file can't be rendered — mark as conversion failed.
                if (!data.preview_url && /^pptx?$/.test(ext)) {
                    setConversionFailed(true);
                    setFileUrl("");
                    setFileType(ext);
                    return;
                }

                setFileUrl(resolveKnowledgePreviewUrl(chosenUrl));
                setFileType(ext);
            })
            .catch((err) => { if (!cancelled) console.error("Failed to load preview URL:", err); })
            .finally(() => { if (!cancelled) setLoading(false); });
        return () => { cancelled = true; };
    }, [fileId, spaceId, identity, embedded]);

    const handleDownloadFile = useCallback(async () => {
        if (!canDownload || !fileId || !spaceId) return;
        try {
            const downloadData = embedded
                ? await getFileDownloadApi(spaceId, fileId, undefined, EMBEDDED_REQUEST_OPTIONS)
                : await getFileDownloadApi(spaceId, fileId);
            if (currentTarget.current !== permissionTarget) return;
            const downloadUrl = downloadData.original_url || downloadData.preview_url;
            if (!downloadUrl) return;

            const link = document.createElement("a");
            link.href = resolveKnowledgePreviewUrl(downloadUrl);
            link.download = fileName;
            link.target = "_blank";
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
        } catch (err) {
            console.error("Failed to download file:", err);
        }
    }, [canDownload, fileId, fileName, spaceId, permissionTarget, embedded]);

    // Mobile layout (<md = 768px): keep a bare preview + floating download (no TopBar).
    const [isMobile, setIsMobile] = useState(false);
    useEffect(() => {
        const mq = window.matchMedia("(max-width: 767px)");
        const update = () => setIsMobile(mq.matches);
        update();
        mq.addEventListener("change", update);
        return () => mq.removeEventListener("change", update);
    }, []);

    const mobileLayout = isMobile && embedded !== "desktop";
    const height = embedded ? "h-full" : "h-screen";

    // Embedded readers and the knowledge list share a document, so only
    // the standalone preview takes over the tab title.
    useEffect(() => {
        if (!mobileLayout || embedded) return;
        const previousTitle = document.title;
        document.title = fileName;
        return () => {
            document.title = previousTitle;
        };
    }, [mobileLayout, embedded, fileName]);

    const renderPreview = (compactMode = false) => {
        if (previewData && isRichPreviewData(previewData)) {
            return (
                <RichKnowledgePreview
                    fileName={fileName}
                    preview={previewData}
                    allowDownload={canDownload}
                    onDownloadFile={handleDownloadFile}
                    compactMode={compactMode}
                    hideFileName={Boolean(embedded)}
                />
            );
        }
        return (
            <FilePreview
                fileName={fileName}
                fileType={fileType}
                fileUrl={fileUrl}
                conversionFailed={conversionFailed}
                allowDownload={canDownload}
                onDownloadFile={handleDownloadFile}
                hideHeader={compactMode}
                hideSidebar={compactMode}
                hideFileName={Boolean(embedded)}
                manageDocumentTitle={!embedded}
            />
        );
    };

    // Loading state while fetching preview URL
    if (loading) {
        return (
            <div className={`${height} flex items-center justify-center bg-bg-page`}>
                {isMobile && <KnowledgeFilePreviewHostBack spaceId={spaceId} />}
                <div className="text-text-3">{localize("com_knowledge.loading")}</div>
            </div>
        );
    }

    // No URL available (skip this guard for pptx conversion failure — handled by FilePreview)
    if (!fileUrl && !conversionFailed && !isRichPreviewData(previewData)) {
        return (
            <div className={`${height} flex items-center justify-center bg-bg-page`}>
                {isMobile && <KnowledgeFilePreviewHostBack spaceId={spaceId} />}
                <div className="text-text-3">{localize("com_knowledge.fetch_preview_link_failed")}</div>
            </div>
        );
    }

    // === Mobile: bare preview + floating download button + bottom AI dock ===
    // Mirrors the channel ArticlePage H5 layout. No TopBar/header; the preview fills
    // the screen, controls float, and the file-chat dock pins to the bottom.
    if (mobileLayout) {
        return (
            <div className={`relative ${height} ${embedded ? "w-full" : "w-screen"} overflow-hidden bg-bg-page`}>
                {/* Bare preview — header hidden, viewer fills the container. */}
                <div className="absolute inset-0">
                    {renderPreview(true)}
                </div>

                <KnowledgeFilePreviewHostBack spaceId={spaceId} />

                {/* Floating top-right download button — styled like ArticlePage's menu button. */}
                {canDownload && (
                    <button
                        type="button"
                        onClick={handleDownloadFile}
                        aria-label={localize("com_knowledge.download_file")}
                        className={`${embedded ? "absolute top-3" : "fixed top-[calc(env(safe-area-inset-top,0px)+12px)]"} right-4 z-10 inline-flex size-9 items-center justify-center rounded-xl border border-black/5 bg-bg-page/70 text-[#212121] shadow-[0_2px_8px_rgba(0,0,0,0.06)] transition-colors hover:bg-bg-page/85`}
                    >
                        <Outlined.Download className="size-5" />
                    </button>
                )}

                {/* Bottom AI dock — file-scoped chat (absolute inset-x-0 bottom-0). */}
                {spaceId && fileId && <FileAiDock spaceId={spaceId} fileId={fileId} />}
            </div>
        );
    }

    // ─── Desktop layout: TopBar + viewer with a bottom-anchored AI dock overlay.
    return (
        <div className={`relative ${height} flex flex-col bg-bg-page overflow-hidden`}>
            <div className="min-h-0 flex-1">
                {renderPreview(false)}
            </div>

            {spaceId && fileId && <FileAiDock spaceId={spaceId} fileId={fileId} />}
        </div>
    );
}
