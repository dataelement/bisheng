import { DownloadIcon, XIcon, ZoomInIcon, ZoomOutIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@bisheng/ui";
import cn from "@bisheng/ui/cn";
import { useTranslation } from "react-i18next";

/** Matches the existing knowledge reader sidebar icon. */
function SidebarToggleIcon({ className }: { className?: string }) {
    return (
        <svg
            className={cn("size-4 shrink-0", className)}
            viewBox="0 0 16 16"
            fill="none"
            xmlns="http://www.w3.org/2000/svg"
            aria-hidden
        >
            <path
                d="M13.1 2H2.9C2.40294 2 2 2.40294 2 2.9V13.1C2 13.5971 2.40294 14 2.9 14H13.1C13.5971 14 14 13.5971 14 13.1V2.9C14 2.40294 13.5971 2 13.1 2Z"
                stroke="currentColor"
                strokeWidth="1.33333"
            />
            <path d="M5 2V14" stroke="currentColor" strokeWidth="1.33333" strokeLinecap="round" />
            <path d="M5 4.90088H2" stroke="currentColor" strokeWidth="1.33333" strokeLinecap="round" />
            <path d="M5 8H2" stroke="currentColor" strokeWidth="1.33333" strokeLinecap="round" />
            <path d="M5 11.0991H2" stroke="currentColor" strokeWidth="1.33333" strokeLinecap="round" />
        </svg>
    );
}

interface FilePreviewToolbarProps {
    fileName: string;
    hideFileName?: boolean;
    /** Show sidebar toggle */
    showSidebar?: boolean;
    sidebarOpen?: boolean;
    onToggleSidebar?: () => void;
    /** Show zoom controls */
    showZoom?: boolean;
    zoomLevel?: number;
    onZoomIn?: () => void;
    onZoomOut?: () => void;
    /** Show page navigation */
    showPagination?: boolean;
    currentPage?: number;
    totalPages?: number;
    onPageChange?: (page: number) => void;
    /** Download */
    onDownload?: () => void;
    /** Close when this toolbar also serves as the enclosing dialog header. */
    onClose?: () => void;
    /** Slot: extra actions rendered at the right side (before download button) */
    actions?: React.ReactNode;
}

export function FilePreviewToolbar({
    fileName,
    hideFileName = false,
    showSidebar = false,
    sidebarOpen = false,
    onToggleSidebar,
    showZoom = true,
    zoomLevel = 100,
    onZoomIn,
    onZoomOut,
    showPagination = false,
    currentPage = 1,
    totalPages = 0,
    onPageChange,
    onDownload,
    onClose,
    actions,
}: FilePreviewToolbarProps) {
    const { t } = useTranslation("shared");
    const [pageInput, setPageInput] = useState(String(currentPage));
    const inputRef = useRef<HTMLInputElement>(null);

    useEffect(() => {
        setPageInput(String(currentPage));
    }, [currentPage]);

    const handlePageSubmit = useCallback(() => {
        const num = parseInt(pageInput, 10);
        if (!isNaN(num) && num >= 1 && num <= totalPages) {
            onPageChange?.(num);
        } else {
            setPageInput(String(currentPage));
        }
        inputRef.current?.blur();
    }, [pageInput, totalPages, currentPage, onPageChange]);

    const handleKeyDown = (e: React.KeyboardEvent) => {
        if (e.key === "Enter") handlePageSubmit();
        if (e.key === "Escape") {
            setPageInput(String(currentPage));
            inputRef.current?.blur();
        }
    };

    // Touch-device detection (initialized synchronously to avoid first-paint flash).
    // Hides zoom controls on phones/tablets (pinch-to-zoom is the natural gesture there)
    // and suppresses the in-page narrow-viewport title row that targets PC users only.
    const [isMobileDevice] = useState(() =>
        typeof window !== "undefined" &&
        window.matchMedia?.("(hover: none) and (pointer: coarse)").matches === true
    );

    return (
        <div className="border-b border-border-base bg-bg-page shrink-0 select-none z-50">
            {/* ===== PC-narrow top row: filename only (PC <768px; hidden on mobile devices) ===== */}
            {!onClose && !hideFileName && !isMobileDevice && (
                <div className="flex md:hidden items-center justify-center px-4 py-3 pb-0">
                    <span
                        className="block min-w-0 truncate text-sm font-semibold text-gray-800 text-center"
                        title={fileName}
                    >
                        {fileName}
                    </span>
                </div>
            )}

            {/* ===== Main row ===== */}
            <div data-slot="file-preview-toolbar" className="flex items-center justify-between px-4 py-4">
                {/* ===== Left: TOC toggle + filename ===== */}
                <div className="flex items-center gap-3 min-w-0 flex-1">
                    {showSidebar && (
                        <div className="flex items-center relative shrink-0">
                            <Button
                                variant="ghost"
                                className={cn(
                                    "group h-8 w-8 rounded-md border p-1.5",
                                    sidebarOpen
                                        ? "border-primary bg-primary/10"
                                        : "border-border-base bg-bg-page hover:bg-fill-1"
                                )}
                                onClick={onToggleSidebar}
                            >
                                <SidebarToggleIcon
                                    className={cn(
                                        "transition-colors",
                                        sidebarOpen ? "text-primary" : "text-text-3 group-hover:text-text-2"
                                    )}
                                />
                            </Button>
                        </div>
                    )}
                    {/* Title in main row: PC ≥md only.
                        Mobile devices hide it; PC <md uses the dedicated top row above. */}
                    {!hideFileName && (onClose || !isMobileDevice) && (
                        <span
                            className={cn(
                                "min-w-0 flex-1 truncate font-semibold",
                                onClose ? "text-body text-text-1" : "hidden text-xl text-gray-800 md:block",
                            )}
                            title={fileName}
                        >
                            {fileName}
                        </span>
                    )}
                </div>

                {/* ===== Center: Zoom + Pagination ===== */}
                <div className="flex gap-[16px] items-center relative shrink-0 justify-center flex-1">
                    {showZoom && !isMobileDevice && (
                        <div className="content-stretch flex gap-[4px] items-center relative shrink-0">
                            <Button aria-label={t("app_chat.zoom_out")} onClick={onZoomOut} disabled={zoomLevel <= 25}
                                variant="ghost" className="w-8 h-8 p-2">
                                <ZoomOutIcon className="text-text-2" />
                            </Button>

                            <div className={cn("bg-bg-page border hover:border-blue-500 cursor-pointer transition-colors border-border-base border-solid content-stretch flex items-center justify-between overflow-clip px-[8px] py-[3px] relative rounded-md shrink-0 w-[88px] h-[32px]", onClose && "max-sm:w-14")}>
                                <div className="content-stretch flex gap-[4px] items-center relative shrink-0">
                                    <p className="font-['PingFang_SC:Regular',sans-serif] leading-[22px] not-italic relative shrink-0 text-text-1 text-[14px] whitespace-nowrap">
                                        {zoomLevel}%
                                    </p>
                                </div>
                            </div>

                            <Button aria-label={t("app_chat.zoom_in")} onClick={onZoomIn} disabled={zoomLevel >= 500}
                                variant="ghost" className="w-8 h-8 p-2">
                                <ZoomInIcon className="text-text-2" />
                            </Button>
                        </div>
                    )}

                    {showPagination && totalPages > 0 && (
                        <div className="content-stretch flex gap-[4px] items-center relative shrink-0">
                            <div className="bg-fill-1 content-stretch flex items-center overflow-clip px-[8px] py-[3px] relative rounded-md shrink-0 w-[40px] h-[28px]">
                                <input
                                    ref={inputRef}
                                    type="text"
                                    value={pageInput}
                                    onChange={(e) => setPageInput(e.target.value)}
                                    onBlur={handlePageSubmit}
                                    onKeyDown={handleKeyDown}
                                    className="w-full text-center bg-transparent outline-none font-['PingFang_SC:Regular',sans-serif] leading-[22px] text-text-1 text-[14px]"
                                />
                            </div>
                            <div className="relative shrink-0 size-[12px] flex items-center justify-center text-text-3">
                                /
                            </div>
                            <p className="font-['PingFang_SC:Regular',sans-serif] leading-[22px] text-text-1 text-[14px] whitespace-nowrap pl-1">
                                {totalPages}
                            </p>
                        </div>
                    )}
                </div>

                {/* ===== Right: actions slot + Download ===== */}
                <div className="content-stretch flex gap-[12px] items-center justify-end relative shrink-0 flex-1">
                    {actions}
                    {onDownload && (
                        <Button
                            aria-label={t("app_chat.download")}
                            onClick={onDownload}
                            variant="outline" className="w-8 h-8 p-2">
                            <DownloadIcon />
                        </Button>
                    )}
                    {onClose && (
                        <Button aria-label={t("app_chat.close")} onClick={onClose}
                            variant="ghost" className="w-8 h-8 shrink-0 p-2">
                            <XIcon />
                        </Button>
                    )}
                </div>
            </div>
        </div>
    );
}
