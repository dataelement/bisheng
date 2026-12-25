import { useRef, useState } from "react";
import {
    Dialog,
    DialogContent,
    DialogHeader,
    DialogTitle,
} from "~/components/ui/Dialog";
import { Button } from "~/components/ui/Button";
import { Input } from "~/components/ui/Input";
import { Avatar, AvatarImage, AvatarName } from "~/components/ui/Avatar";
import { useLocalize } from "~/hooks";
import useMediaQuery from "~/hooks/useMediaQuery";
import { CrawlFeedbackDialog } from "./CrawlFeedbackDialog";
import type { CrawlPreview } from "../hooks/useCrawlQueue";
import { ChannelRightSmallUpIcon } from "~/components/icons/channels";
import { CrawlingIllustration, EmptyStateIllustration } from "~/components/illustrations";
import { cn } from "~/utils";
import { crawlErrorMessageKey } from "./crawlErrorUtils";

type CrawlStatus = "loading" | "success" | "error";

interface PreviewBodyProps {
    url: string;
    status: CrawlStatus;
    previewData: CrawlPreview | null;
    errorCode: number | null;
    noHoverDevice: boolean;
}

/** Shared preview body — URL input + loading/success/error states (no header / no footer). */
function PreviewBody({ url, status, previewData, errorCode, noHoverDevice }: PreviewBodyProps) {
    const localize = useLocalize();
    const [isArticlesScrolling, setIsArticlesScrolling] = useState(false);
    const articlesScrollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    const handleArticlesScroll = () => {
        setIsArticlesScrolling(true);
        if (articlesScrollTimerRef.current) clearTimeout(articlesScrollTimerRef.current);
        articlesScrollTimerRef.current = setTimeout(() => setIsArticlesScrolling(false), 500);
    };

    return (
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-4 py-4 sm:px-6">
            <div>
                {/* readonly, not disabled (组件-Input输入框.md §5.2): the URL is valid
                    content the user may select and copy. */}
                <Input value={url} readOnly />
            </div>

            {status === "loading" && (
                <div className="flex flex-1 flex-col items-center justify-center gap-4 py-12">
                    <CrawlingIllustration className="w-[120px] h-[120px]" />
                    <p className="text-[14px] font-normal text-text-3">
                        {localize("com_subscription.crawling_waiting") || localize("com_subscription.crawling_please_wait")}
                    </p>
                </div>
            )}

            {status === "success" && previewData && (
                <div
                    className={cn(
                        "flex min-w-0 flex-col",
                        previewData.articles?.length ? "min-h-0 flex-1" : "shrink-0"
                    )}
                >
                    <div
                        className={cn(
                            "flex min-w-0 flex-col overflow-hidden rounded-lg border border-border-base p-3",
                            previewData.articles?.length ? "min-h-0 flex-1" : "shrink-0"
                        )}
                    >
                        <div className="flex shrink-0 items-center gap-3">
                            <Avatar className="h-10 w-10 border border-border-base">
                                {previewData.icon ? (
                                    <AvatarImage src={previewData.icon} alt={previewData.name} />
                                ) : (
                                    <AvatarName name={previewData.name} className="text-xs" />
                                )}
                            </Avatar>
                            <div className="min-w-0">
                                <p className="text-[14px] font-medium text-text-1">
                                    {previewData.name}
                                </p>
                                <a
                                    href={url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="break-all text-[12px] text-blue-500 hover:underline"
                                >
                                    {url}
                                </a>
                            </div>
                        </div>
                        {previewData.articles && previewData.articles.length > 0 && (
                            <>
                                <p className="mb-2 mt-4 shrink-0 text-[14px] font-medium text-text-1">
                                    {localize("com_subscription.parsed_articles")}
                                </p>
                                <div
                                    className="min-h-0 flex-1 space-y-2 overflow-y-auto scroll-on-scroll pr-0.5"
                                    onScroll={handleArticlesScroll}
                                    data-scrolling={isArticlesScrolling ? "true" : "false"}
                                >
                                    {previewData.articles.map((a, i) => (
                                        <a
                                            key={i}
                                            href={a.url}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className={cn(
                                                "flex min-w-0 items-center gap-1 text-[13px] text-blue-500",
                                                noHoverDevice ? "" : "group/item hover:text-blue-500"
                                            )}
                                        >
                                            <span
                                                className={cn(
                                                    "mr-2 h-[6px] w-[6px] flex-shrink-0 rounded-full",
                                                    noHoverDevice ? "bg-blue-500" : "bg-fill-4 group-hover/item:bg-blue-500"
                                                )}
                                                aria-hidden
                                            />
                                            <span
                                                className={cn(
                                                    "min-w-0 flex-1 truncate underline-offset-2",
                                                    noHoverDevice ? "underline" : "group-hover/item:underline"
                                                )}
                                            >
                                                {a.title}
                                            </span>
                                            <ChannelRightSmallUpIcon
                                                className={cn(
                                                    "h-4 w-4 flex-shrink-0 text-inherit transition-opacity",
                                                    noHoverDevice ? "opacity-100" : "opacity-0 group-hover/item:opacity-100"
                                                )}
                                            />
                                        </a>
                                    ))}
                                </div>
                            </>
                        )}
                    </div>
                </div>
            )}

            {status === "error" && (
                <div className="flex min-h-[270px] flex-1 flex-col justify-between rounded border border-border-base px-6 py-8">
                    <div className="flex flex-1 flex-col items-center justify-center text-center">
                        <EmptyStateIllustration className="mb-4 size-[80px]" />
                        <p className="text-[14px] leading-6 text-text-2">
                            {localize(crawlErrorMessageKey(errorCode))}
                        </p>
                    </div>
                </div>
            )}
        </div>
    );
}

/** Footer "提交人工爬取需求" button — opens a feedback dialog. */
function FeedbackTrigger({ onOpen }: { onOpen: () => void }) {
    const localize = useLocalize();
    return (
        <button
            type="button"
            className="inline-flex flex-wrap items-baseline gap-x-1 text-left text-[14px] leading-relaxed"
            onClick={onOpen}
        >
            <span className="text-text-2">
                {localize("com_subscription.unsatisfied_with_crawl_prompt")}
            </span>
            <span className="font-normal text-blue-500">
                {localize("com_subscription.submit_manual_crawl_request")}
            </span>
        </button>
    );
}

// ─── Dialog (view-only flow — opened from CrawlQueuePanel item) ────────────

export interface CrawlPreviewDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    url: string;
    /** Required for view mode — preview comes from queue, not re-fetched. */
    initialPreview: CrawlPreview;
}

/** 队列项点击查看：只读 Dialog，不发请求，不展示加错误态。 */
export function CrawlPreviewDialog({ open, onOpenChange, url, initialPreview }: CrawlPreviewDialogProps) {
    const localize = useLocalize();
    const noHoverDevice = useMediaQuery("(hover: none)");
    const [feedbackDialogOpen, setFeedbackDialogOpen] = useState(false);

    return (
        <Dialog modal open={open} onOpenChange={onOpenChange}>
            <DialogContent
                className="w-[600px] h-[600px] max-w-[600px] flex flex-col bg-white text-[14px] [&>button]:hidden z-[100]"
                overlayClassName="z-[100]"
                onPointerDownOutside={(e) => e.preventDefault()}
                onInteractOutside={(e) => e.preventDefault()}
            >
                <DialogHeader>
                    <DialogTitle className="text-[16px] font-medium">
                        {localize("com_subscription.crawled_content_preview")}
                    </DialogTitle>
                </DialogHeader>

                <PreviewBody
                    url={url}
                    status="success"
                    previewData={initialPreview}
                    errorCode={null}
                    noHoverDevice={noHoverDevice}
                />

                <div className="mt-auto flex shrink-0 flex-col gap-3 border-t border-border-base px-4 py-4 sm:px-6">
                    <FeedbackTrigger onOpen={() => setFeedbackDialogOpen(true)} />
                    <div className="flex justify-end">
                        <Button
                            onClick={() => onOpenChange(false)}
                            className="h-8 rounded-md px-4 inline-flex items-center justify-center leading-none text-[14px] !font-normal bg-blue-500 hover:bg-blue-400 text-white btn-brand-primary"
                        >
                            {localize("com_subscription.ok")}
                        </Button>
                    </div>
                </div>
            </DialogContent>

            <CrawlFeedbackDialog open={feedbackDialogOpen} onOpenChange={setFeedbackDialogOpen} />
        </Dialog>
    );
}
