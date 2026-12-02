/**
 * FilePreviewPage — business page for file preview.
 * Renders the file preview with a bottom-anchored AI dock (mirrors the knowledge
 * space dock pattern). This is the route-level component; FilePreview itself is
 * a reusable, decoupled component.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams, useSearchParams } from "react-router-dom";
import { Outlined } from "bisheng-icons";
import { getFileDownloadApi, getFilePreviewApi } from "~/api/knowledge";
import request from "~/api/request";
import { downloadKnowledgeUrl, isProviderContentUrl } from "~/pages/knowledge/knowledgeUtils";
import { getMyResourcePermissions } from "~/api/permission";
import type { KnowledgeFilePreview } from "~/api/knowledge";
import { FileAiDock } from "~/pages/Subscription/AiChat/FileAiDock";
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

const AUDIO_EXTENSIONS = new Set(["mp3", "wav", "m4a", "aac", "flac", "ogg"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "mov", "avi", "mkv", "webm"]);

/**
 * File types this app renders locally from the original bytes.
 *
 * A provider space can hand over the original file behind the download action;
 * rendering it keeps the real layout instead of the parsed text excerpt. Only
 * formats with an existing viewer are listed — anything else stays on the
 * excerpt, which is the representation the capabilities guarantee.
 */
const RENDERABLE_ORIGINAL = new Set(["pdf", "docx", "xlsx", "png", "jpg", "jpeg", "gif", "bmp", "webp", "md", "markdown"]);

/**
 * Markdown is asked for by name: the excerpt is a bounded sample of parsed text,
 * so the document only keeps headings, lists, tables and code fences when the
 * viewer is told to parse it instead of printing it literally.
 */
const MARKDOWN_EXTENSIONS = new Set(["md", "markdown"]);

/**
 * A provider content handle (`/api/v1/.../content/preview|download`) is the only
 * preview URL that lives under `/api/v1`, so it passes the browser-facing
 * admission layer like any other API call. A super admin's session is admitted
 * only when the request names its management tenant, and that header is added by
 * the app's HTTP client — never by a bare `<a>`/`fetch` from a viewer. Reading the
 * excerpt through the client and handing the viewer a `blob:` URL keeps the
 * admission rule intact (see `isProviderContentUrl` in knowledgeUtils).
 */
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

export default function FilePreviewPage() {
    const localize = useLocalize();
    const { fileId } = useParams<{ fileId: string }>();
    const [searchParams] = useSearchParams();
    // A deep link may omit `?name=` (the Wiki source list, bookmarks, shared
    // links). The preview response carries the real name, so the page starts on
    // the placeholder and swaps it in once the file is known — otherwise the
    // unknown extension forced every file onto the parsed-text excerpt.
    const nameParam = searchParams.get("name") || "";
    const [resolvedName, setResolvedName] = useState("");
    const fileName = nameParam || resolvedName || localize("com_knowledge.unknown_file");
    const spaceId = searchParams.get("spaceId") || "";
    const { user } = useAuthContext();
    const identity = JSON.stringify([user?.id, user?.role, user?.tenant_id]);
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
        const objectUrls: string[] = [];
        setLoading(true);
        setConversionFailed(false);
        setPreviewData(null);
        setFileUrl("");
        getFilePreviewApi(spaceId, fileId)
            .then(async (data) => {
                if (cancelled) return;
                // The name the viewer and the format decision both use: the link's
                // `name` when present, else the one the backend resolved.
                const knownName = nameParam || data.file_name || "";
                if (!nameParam && knownName) setResolvedName(knownName);
                // A controlled text excerpt is never an original-file URL, even for a PDF or DOCX.
                if (data.media_kind === "text_excerpt") {
                    // A provider space may also offer the original bytes (download-gated).
                    // Render those with the viewer for this extension; anything else —
                    // including a denied read — falls back to the excerpt below.
                    const ext = extractExtFromUrl(knownName, "");
                    if (RENDERABLE_ORIGINAL.has(ext) && isProviderContentUrl(data.original_url)) {
                        try {
                            const original = await request.get<Blob>(data.original_url, { responseType: "blob" });
                            if (cancelled) return;
                            const objectUrl = URL.createObjectURL(original);
                            objectUrls.push(objectUrl);
                            setFileType(ext);
                            setFileUrl(objectUrl);
                            return;
                        } catch {
                            // Fall through to the excerpt.
                        }
                    }
                    const expected = `/api/v1/knowledge/space/${encodeURIComponent(spaceId)}/files/${encodeURIComponent(fileId)}/content/preview?`;
                    const url = data.preview_url;
                    // The excerpt is a plain-text derivative, never the file. For a
                    // markdown document that text is still markdown source, so parse
                    // it; every other format keeps the literal text view.
                    setFileType(MARKDOWN_EXTENSIONS.has(ext) ? "md" : "txt");
                    if (!url.startsWith(expected)) {
                        setFileUrl("");
                        return;
                    }
                    // Read through the app client: a bare fetch by the viewer cannot
                    // name the management tenant, which a super admin's session requires.
                    const blob = await request.get<Blob>(url, { responseType: "blob" });
                    if (cancelled) return;
                    const objectUrl = URL.createObjectURL(blob);
                    objectUrls.push(objectUrl);
                    setFileUrl(objectUrl);
                    return;
                }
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
        return () => {
            cancelled = true;
            objectUrls.forEach((url) => URL.revokeObjectURL(url));
        };
    }, [fileId, spaceId, identity, nameParam]);

    const handleDownloadFile = useCallback(async () => {
        if (!canDownload || !fileId || !spaceId) return;
        try {
            const downloadData = await getFileDownloadApi(spaceId, fileId);
            if (currentTarget.current !== permissionTarget) return;
            const downloadUrl = downloadData.original_url || downloadData.preview_url;
            if (!downloadUrl) return;

            // Provider handles are read through the app client (their route needs the
            // management-tenant header); plain URLs keep the direct navigation.
            await downloadKnowledgeUrl(downloadUrl, fileName);
        } catch (err) {
            console.error("Failed to download file:", err);
        }
    }, [canDownload, fileId, fileName, spaceId, permissionTarget]);

    // Mobile layout (<md = 768px): keep a bare preview + floating download (no TopBar).
    const [isMobile, setIsMobile] = useState(false);
    useEffect(() => {
        const mq = window.matchMedia("(max-width: 767px)");
        const update = () => setIsMobile(mq.matches);
        update();
        mq.addEventListener("change", update);
        return () => mq.removeEventListener("change", update);
    }, []);

    // Mobile only: drive the browser tab title to the file name, restoring the
    // previous title on unmount so navigating back doesn't leave it stuck.
    // (Desktop keeps FilePreview/index's own title sync.)
    useEffect(() => {
        if (!isMobile) return;
        const previousTitle = document.title;
        document.title = fileName;
        return () => {
            document.title = previousTitle;
        };
    }, [isMobile, fileName]);

    const renderPreview = (compactMode = false) => {
        if (previewData && isRichPreviewData(previewData)) {
            return (
                <RichKnowledgePreview
                    fileName={fileName}
                    preview={previewData}
                    allowDownload={canDownload}
                    onDownloadFile={handleDownloadFile}
                    compactMode={compactMode}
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
            />
        );
    };

    // Loading state while fetching preview URL
    if (loading) {
        return (
            <div className="h-screen flex items-center justify-center bg-bg-page">
                <div className="text-text-3">{localize("com_knowledge.loading")}</div>
            </div>
        );
    }

    // No URL available (skip this guard for pptx conversion failure — handled by FilePreview)
    if (!fileUrl && !conversionFailed && !isRichPreviewData(previewData)) {
        return (
            <div className="h-screen flex items-center justify-center bg-bg-page">
                <div className="text-text-3">{localize("com_knowledge.fetch_preview_link_failed")}</div>
            </div>
        );
    }

    // === Mobile: bare preview + floating download button + bottom AI dock ===
    // Mirrors the channel ArticlePage H5 layout. No TopBar/header; the preview fills
    // the screen, controls float, and the file-chat dock pins to the bottom.
    if (isMobile) {
        return (
            <div className="relative h-screen w-screen overflow-hidden bg-bg-page">
                {/* Bare preview — header hidden, viewer fills the container. */}
                <div className="absolute inset-0">
                    {renderPreview(true)}
                </div>

                {/* Floating top-right download button — styled like ArticlePage's menu button. */}
                {canDownload && (
                    <button
                        type="button"
                        onClick={handleDownloadFile}
                        aria-label={localize("com_knowledge.download_file")}
                        className="fixed right-4 top-[calc(env(safe-area-inset-top,0px)+12px)] z-10 inline-flex size-9 items-center justify-center rounded-xl border border-black/5 bg-bg-page/70 text-[#212121] shadow-[0_2px_8px_rgba(0,0,0,0.06)] transition-colors hover:bg-bg-page/85"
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
        <div className="relative h-screen flex flex-col bg-bg-page overflow-hidden">
            <div className="min-h-0 flex-1">
                {renderPreview(false)}
            </div>

            {spaceId && fileId && <FileAiDock spaceId={spaceId} fileId={fileId} />}
        </div>
    );
}
