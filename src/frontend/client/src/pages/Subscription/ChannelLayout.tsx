import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import React, {
  useState,
  useRef,
  useCallback,
  useLayoutEffect,
} from "react";
import { useNavigate } from "react-router-dom";
import { useUnactivate } from "react-activation";
import { Article, Channel, getArticleDetailApi } from "~/api/channels";
import NavToggle from "~/components/Nav/NavToggle";
import { ArticleList } from "./ArticleList/ArticleList";
import { ArticleDetail } from "./Article/ArticleDetail";
import { useResizablePanel } from "./hooks/useResizablePanel";
import { cn } from "~/utils";
import { MODULE_PAGE_DESKTOP_FRAME } from "~/components/ModuleHome";
import desktopLayout from "./ChannelLayout.module.css";

interface ChannelLayoutProps {
  channel: Channel;
  onFullScreen?: (article: Article) => void;

  onChannelSelect?: (channel: Channel | null) => void;
  onChannelSettings?: (channel: Channel) => void;
  onCreateChannel?: () => void;
}

const MIN_LEFT_WIDTH = 480;
const MIN_RIGHT_WIDTH = 480;

// Geometry of ArticleList's two-column browse grid. The default split width is
// derived from these so the left column's article width stays identical whether
// the detail panel is open or closed. Keep in sync with ArticleList: the grid
// wrapper uses px-6 gutters in the browser; desktop reading has a 24px end gutter.
const LIST_GUTTER = 24; // px-6 horizontal padding on each side of the list
const GRID_GAP = 16; // gap-x-4 between grid columns
const GRID_DIVIDER = 1; // 1px vertical divider column between the two cards

/**
 * Width the left list should take so its single column matches the FIRST column
 * of the two-column browse grid.
 *
 * Card width = (browse content width − 2·gap − divider) / 2. The browser's
 * content uses 24px gutters; desktop browsing uses the shared 960px column.
 * The measured container already excludes desktop page gutters. Reading adds
 * back the browser's two gutters, or the desktop list's one divider-side gutter.
 */
const getDefaultLeftWidth = (containerWidth: number, desktop = false) => {
  // Only the shared CSS frame owns outer gutters; do not subtract them twice.
  const browseContentWidth = desktop
    ? Math.min(960, containerWidth)
    : containerWidth - LIST_GUTTER * 2;
  const columnWidth = (browseContentWidth - GRID_GAP * 2 - GRID_DIVIDER) / 2;
  return columnWidth + LIST_GUTTER * (desktop ? 1 : 2);
};

export function ChannelLayout({
  channel,
  onFullScreen,
  onChannelSelect,
  onChannelSettings,
  onCreateChannel,
}: ChannelLayoutProps) {
  const {
    channel: runtimeChannel,
    layout: { isNarrowViewport },
    capabilities: { hasHostChatHeader },
  } = useClientEnvironment();
  const usesEmbeddedReader = runtimeChannel === "desktop" || hasHostChatHeader;
  const navigate = useNavigate();
  const [selectedArticle, setSelectedArticle] = useState<Article | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [embeddedDetailReady, setEmbeddedDetailReady] = useState(false);
  const [embeddedFullscreen, setEmbeddedFullscreen] = useState(false);
  const detailRequest = useRef(0);

  const closeEmbeddedFullscreen = useCallback(() => setEmbeddedFullscreen(false), []);
  useUnactivate(closeEmbeddedFullscreen);

  const [isToggleHovering, setIsToggleHovering] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  const {
    leftWidth,
    canSplit,
    isResizing,
    startResizing,
    resetToDefault,
  } = useResizablePanel({
    // v2: the default is now derived from the two-column grid geometry
    // (getDefaultLeftWidth) instead of a fixed 0.5 ratio. Bump the key so any
    // stale ratio persisted under the old default is ignored, letting the new
    // geometry-aligned default take effect.
    storageKey: "article-split-ratio-v2",
    defaultRatio: 0.5,
    minLeftWidth: MIN_LEFT_WIDTH,
    minRightWidth: MIN_RIGHT_WIDTH,
    containerRef,
    enabled: Boolean(selectedArticle) && !embeddedFullscreen,
    defaultLeftWidth: (width) => getDefaultLeftWidth(width, runtimeChannel === "desktop"),
  });

  const handleArticleSelect = useCallback(
    async (article: Article | null) => {
      const request = ++detailRequest.current;
      if (usesEmbeddedReader) {
        setEmbeddedDetailReady(false);
        closeEmbeddedFullscreen();
      }
      if (!article) {
        setDetailLoading(false);
        setSelectedArticle(null);
        return;
      }

      // H5: navigate to the standalone article page in the SAME tab so the user can use the
      // browser back button to return to the channel; ArticlePage takes care of setting
      // document.title to the article title and restoring it on unmount.
      if (runtimeChannel === "web" && isNarrowViewport) {
        navigate(`/channel/${article.channelId}/article/${article.id}`);
        return;
      }

      setSelectedArticle(article);
      setDetailLoading(true);

      try {
        const detail = await getArticleDetailApi(article.id, article.channelId);
        if (request !== detailRequest.current) return;
        if (usesEmbeddedReader) {
          const review = detail.sensitive_review ?? article.sensitiveReview;
          setEmbeddedDetailReady(review?.can_view !== false);
        }

        setSelectedArticle((prev) => {
          if (prev?.id !== article.id) return prev;
          return {
            ...prev,
            content_html: detail.content_html || prev.content_html || "",
            url: detail.source_url || prev.url,
            coverImage: detail.cover_image || prev.coverImage,
            publishedAt: detail.publish_time || prev.publishedAt,
            sensitiveReview: detail.sensitive_review || prev.sensitiveReview,
          };
        });
      } catch (e) {
        console.error("Failed to load article detail:", e);
        // Retain the list data if the detail request fails.
      } finally {
        if (request === detailRequest.current) setDetailLoading(false);
      }
    },
    [closeEmbeddedFullscreen, runtimeChannel, isNarrowViewport, navigate, usesEmbeddedReader],
  );

  const splitDetail = canSplit && Boolean(selectedArticle);

  // Each time the panel goes from closed → open, re-assert the geometry-aligned
  // default width so the left column matches the two-column browse layout. A
  // width the user dragged earlier doesn't leak into the next open — satisfies
  // "left column width stays consistent when not manually resized".
  const wasOpenRef = useRef(false);
  useLayoutEffect(() => {
    const isOpen = !!selectedArticle;
    if (isOpen && !wasOpenRef.current) resetToDefault();
    wasOpenRef.current = isOpen;
  }, [selectedArticle, resetToDefault]);

  return (
    <div
      className={cn(
        MODULE_PAGE_DESKTOP_FRAME,
        desktopLayout.frame,
        selectedArticle && desktopLayout.expanded,
        "relative flex h-full min-h-0 min-w-0 w-full flex-1 flex-col overflow-hidden bg-white",
      )}
    >
      <div
        ref={containerRef}
        className="relative flex h-full min-h-0 min-w-0 w-full flex-1 overflow-hidden bg-white"
      >
        {/* Transparent overlay during drag — prevents children from stealing mouse events */}
        {isResizing && splitDetail && (
          <div className="fixed inset-0 z-50 cursor-col-resize" />
        )}
        {/* The list uses full width until both columns can fit. */}
        <div
          key="article-list"
          hidden={!canSplit && Boolean(selectedArticle)}
          style={
            splitDetail
              ? { width: `${leftWidth}px` }
              : !canSplit && selectedArticle
                ? { display: "none" }
                : undefined
          }
          className={cn(
            "flex min-h-0 h-full min-w-0 flex-col overflow-hidden",
            splitDetail ? "shrink-0" : "w-full flex-1",
            // Preserve list geometry and scroll position while the article covers it.
            embeddedFullscreen && "invisible",
          )}
        >
          <ArticleList
            channel={channel}
            onArticleSelect={handleArticleSelect}
            selectedArticleId={selectedArticle?.id}
            onChannelSelect={onChannelSelect}
            onChannelSettings={onChannelSettings}
            onCreateChannel={onCreateChannel}
          />
        </div>

        {/* Splitter only when the selected detail fits beside the list. */}
        {splitDetail && !embeddedFullscreen && (
          <div className="relative w-px min-w-[1px] max-w-[1px] shrink-0">
            <div
              onMouseDown={startResizing}
              className="group absolute inset-y-0 left-1/2 z-10 flex w-4 -translate-x-1/2 cursor-col-resize justify-center"
            >
              <div className="pointer-events-none w-px self-stretch bg-fill-3 transition-[width,background-color] duration-150 group-hover:w-[2px] group-hover:bg-[#999999] group-active:w-[2px] group-active:bg-[#999999]" />
            </div>
          </div>
        )}

        {selectedArticle && (
          <div
            key="article-detail"
            className={cn(
              "relative h-full min-w-0 flex-1 bg-white",
              splitDetail && !embeddedFullscreen && desktopLayout.detailPane,
              !canSplit && !embeddedFullscreen && "absolute inset-0 z-[35] flex flex-col",
              embeddedFullscreen && "absolute inset-0 z-50 mx-auto w-full max-w-[1000px]",
            )}
          >
            {canSplit && !embeddedFullscreen && (
              <NavToggle
                navVisible={true}
                onToggle={() => setSelectedArticle(null)}
                isHovering={isToggleHovering}
                setIsHovering={setIsToggleHovering}
                side="right"
                className="absolute top-1/2 z-[10]"
              />
            )}
            <ArticleDetail
              article={selectedArticle}
              loading={detailLoading}
              compactMode={!canSplit && !embeddedFullscreen}
              preserveAiDraft
              onBack={!canSplit && !embeddedFullscreen ? () => setSelectedArticle(null) : undefined}
              embeddedFullscreen={usesEmbeddedReader ? embeddedFullscreen : undefined}
              onExitEmbeddedFullscreen={closeEmbeddedFullscreen}
              fullscreenDisabled={usesEmbeddedReader && !embeddedDetailReady}
              onFullScreen={() => {
                if (usesEmbeddedReader) {
                  if (embeddedDetailReady) setEmbeddedFullscreen(true);
                } else {
                  onFullScreen?.(selectedArticle);
                }
              }}
            />
          </div>
        )}
      </div>
    </div>
  );
}
