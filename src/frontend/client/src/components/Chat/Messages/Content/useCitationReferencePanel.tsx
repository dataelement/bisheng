import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import useLocalize from "~/hooks/useLocalize";
import useMediaQuery from "~/hooks/useMediaQuery";
import usePrefersMobileLayout from "~/hooks/usePrefersMobileLayout";
import { cn } from "~/utils";
import { CHAT_PANEL_DOCK_MIN_WIDTH } from "../../chatPanelDock";
import CitationDocumentPreviewDrawer from "./CitationDocumentPreviewDrawer";
import CitationReferencesDrawer, {
  type CitationReferencesDesktopPayload,
} from "./CitationReferencesDrawer";

const CITATION_BROWSER_SMALL_BREAKPOINT = 768;

type UseCitationReferencePanelOptions = {
  hasMessages: boolean;
  contentWidth: number;
};

interface DockedCitationPanelProps {
  open: boolean;
  previewing: boolean;
  contentWidth: number;
  children: ReactNode;
}

const DEFAULT_WIDTH = 480;
const MIN_WIDTH = 360;

function DockedCitationPanel({
  open,
  previewing,
  contentWidth,
  children,
}: DockedCitationPanelProps) {
  const localize = useLocalize();
  const [preferredWidth, setPreferredWidth] = useState(DEFAULT_WIDTH);
  const [drag, setDrag] = useState<{
    x: number;
    width: number;
    pointerId: number;
  } | null>(null);
  const maxWidth = Math.floor(contentWidth) - 400;
  const clamp = (value: number) =>
    Math.max(MIN_WIDTH, Math.min(maxWidth, Math.round(value)));
  const width = previewing ? clamp(preferredWidth) : DEFAULT_WIDTH;
  const resizable = open && previewing;
  useEffect(() => {
    if (!resizable) setDrag(null);
  }, [resizable]);

  return (
    <div
      className={cn(
        "relative min-h-0 shrink-0 overflow-hidden",
        !drag &&
          "transition-[width,opacity,padding] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)]",
        open ? "p-1 opacity-100" : "pointer-events-none p-0 opacity-0",
      )}
      style={{ width: open ? width : 0 }}
    >
      {resizable && (
        <div
          role="separator"
          aria-label={localize("com_message.document_preview")}
          aria-orientation="vertical"
          aria-valuemin={MIN_WIDTH}
          aria-valuemax={maxWidth}
          aria-valuenow={width}
          tabIndex={0}
          className="group absolute inset-y-0 left-0 z-10 w-2 cursor-col-resize touch-none select-none outline-none"
          onPointerDown={(event) => {
            if (event.button !== 0 || !event.isPrimary) return;
            event.preventDefault();
            event.currentTarget.setPointerCapture(event.pointerId);
            setDrag({ x: event.clientX, width, pointerId: event.pointerId });
          }}
          onPointerMove={(event) => {
            if (drag && drag.pointerId === event.pointerId) {
              setPreferredWidth(clamp(drag.width + drag.x - event.clientX));
            }
          }}
          onLostPointerCapture={() => setDrag(null)}
          onDoubleClick={() => setPreferredWidth(DEFAULT_WIDTH)}
          onKeyDown={(event) => {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            event.preventDefault();
            setPreferredWidth(
              clamp(width + (event.key === "ArrowLeft" ? 16 : -16)),
            );
          }}
        >
          <span
            className={cn(
              "absolute inset-y-0 left-1/2 w-0.5 bg-blue-500 group-hover:opacity-100 group-focus-visible:opacity-100",
              !drag && "opacity-0",
            )}
          />
        </div>
      )}
      {children && (
        <div
          data-citation-popover-surface
          className="h-full"
          style={{ minWidth: width - 8 }}
          onClick={(event) => event.stopPropagation()}
          onPointerDown={(event) => event.stopPropagation()}
        >
          {children}
        </div>
      )}
    </div>
  );
}

export function useCitationReferencePanel({
  hasMessages,
  contentWidth,
}: UseCitationReferencePanelOptions) {
  const isH5 = usePrefersMobileLayout();
  const isCitationMobile = isH5;
  const isPhoneViewport = useMediaQuery("(max-width: 576px)");

  const useInlineCitationPanel = useMediaQuery(
    `(min-width: ${CITATION_BROWSER_SMALL_BREAKPOINT}px)`,
  );

  const usePortaledInlineCitationPanel = contentWidth < CHAT_PANEL_DOCK_MIN_WIDTH;
  const [desktopView, setDesktopView] = useState<"list" | "document-preview">(
    "list",
  );
  const [citationPanelPayload, setCitationPanelPayload] =
    useState<CitationReferencesDesktopPayload | null>(null);
  const [citationPanelOpen, setCitationPanelOpen] = useState(false);
  const [inlineCitationPortalReady, setInlineCitationPortalReady] =
    useState(false);

  useEffect(() => {
    setInlineCitationPortalReady(true);
  }, []);

  const handleCloseCitationPanel = useCallback(() => {
    setCitationPanelOpen(false);
  }, []);

  const handleOpenCitationPanel = useCallback(
    (payload: CitationReferencesDesktopPayload) => {
      if (isCitationMobile) {
        return;
      }

      setCitationPanelPayload(payload);
      setCitationPanelOpen(true);
    },
    [isCitationMobile],
  );

  useEffect(() => {
    if (!hasMessages) {
      setCitationPanelOpen(false);
    }
  }, [hasMessages]);

  const citationPanelContent = (
    <CitationReferencesDrawer
      panelOnly
      desktopMode="inline-panel"
      open={citationPanelOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen) {
          handleCloseCitationPanel();
        }
      }}
      panelClassName="h-full w-full max-w-none bg-[#FBFBFB]"
      messageId={citationPanelPayload?.messageId}
      content={citationPanelPayload?.content ?? ""}
      webContent={citationPanelPayload?.webContent}
      citations={citationPanelPayload?.citations}
      referenceItems={citationPanelPayload?.referenceItems ?? []}
      initialDocumentPreview={citationPanelPayload?.initialDocumentPreview}
      desktopPreviewVariant="standard"
    />
  );

  const citationPanelElement = useMemo(() => {
    // From CHAT_PANEL_DOCK_MIN_WIDTH: in-flow docked panel that stays mounted, so open/close animates its
    // width + opacity + padding with the same easing as the task-mode workspace
    // docked card — instead of a hard mount/unmount with a one-way slide-in.
    // overflow-hidden clips the content while the inner box keeps a min-width, so
    // it slides/clips rather than reflowing as the panel collapses.
    const isInlineFlowPanel =
      useInlineCitationPanel &&
      !usePortaledInlineCitationPanel &&
      !isCitationMobile;
    if (isInlineFlowPanel) {
      const inlineOpen = citationPanelOpen && !!citationPanelPayload;
      return (
        <DockedCitationPanel
          open={inlineOpen}
          previewing={desktopView === "document-preview"}
          contentWidth={contentWidth}
        >
          {citationPanelPayload && (
            <CitationReferencesDrawer
              panelOnly
              onDesktopViewChange={setDesktopView}
              desktopMode="inline-panel"
              open={citationPanelOpen}
              onOpenChange={(nextOpen) => {
                if (!nextOpen) {
                  handleCloseCitationPanel();
                }
              }}
              panelClassName="h-full w-full overflow-hidden rounded-lg border border-border-base bg-[#FBFBFB]"
              messageId={citationPanelPayload.messageId}
              content={citationPanelPayload.content}
              webContent={citationPanelPayload.webContent}
              citations={citationPanelPayload.citations}
              referenceItems={citationPanelPayload.referenceItems}
              initialDocumentPreview={
                citationPanelPayload.initialDocumentPreview
              }
            />
          )}
        </DockedCitationPanel>
      );
    }

    if (!citationPanelOpen || !citationPanelPayload) {
      return null;
    }

    if (isCitationMobile) {
      if (citationPanelPayload.initialDocumentPreview) {
        return (
          <CitationDocumentPreviewDrawer
            preview={citationPanelPayload.initialDocumentPreview}
            onClose={handleCloseCitationPanel}
          />
        );
      }

      if (isPhoneViewport) {
        return (
          <div className="fixed inset-0 z-[120] flex h-[100dvh] min-h-0 flex-col overflow-hidden overscroll-contain bg-white">
            {citationPanelContent}
          </div>
        );
      }

      return (
        <div
          data-citation-popover-surface
          className={cn(
            "fixed inset-y-0 right-0 z-[130] flex min-h-0 flex-col overflow-hidden border-l border-border-base bg-white shadow-[-8px_0_28px_rgba(0,0,0,0.08)] animate-in slide-in-from-right duration-300",
            "rounded-tl-lg",
            "min-w-[260px] w-[min(520px,42vw)] max-[580px]:min-w-[240px] max-[580px]:w-[min(360px,calc(100vw-40px))]",
          )}
          onClick={(event) => event.stopPropagation()}
          onPointerDown={(event) => event.stopPropagation()}
        >
          {citationPanelContent}
        </div>
      );
    }

    // Narrower chat area: portaled fixed overlay (docked case handled above).
    if (useInlineCitationPanel) {
      if (!inlineCitationPortalReady) {
        return null;
      }
      return createPortal(
        <div
          data-citation-popover-surface
          className={cn(
            "fixed inset-y-0 right-0 z-[150] flex min-h-0 flex-col overflow-hidden border-l border-border-base bg-white shadow-[-8px_0_28px_rgba(0,0,0,0.1)] animate-in slide-in-from-right duration-300",
            "rounded-tl-lg",
            "w-[min(480px,100vw)]",
          )}
          onClick={(event) => event.stopPropagation()}
          onPointerDown={(event) => event.stopPropagation()}
        >
          {citationPanelContent}
        </div>,
        document.body,
      );
    }

    return (
      <div className="pointer-events-none fixed inset-0 z-[130] flex justify-end">
        <div
          data-citation-popover-surface
          className={cn(
            "relative z-10 flex min-h-0 min-w-0 flex-col bg-white pointer-events-auto shadow-[0_8px_24px_rgba(0,0,0,0.12)] animate-in slide-in-from-right duration-300 [height:100dvh]",
            "w-[min(520px,calc(100vw-24px))]",
          )}
          onClick={(event) => event.stopPropagation()}
          onPointerDown={(event) => event.stopPropagation()}
        >
          <CitationReferencesDrawer
            panelOnly
            desktopMode="inline-panel"
            open={citationPanelOpen}
            onOpenChange={(nextOpen) => {
              if (!nextOpen) {
                handleCloseCitationPanel();
              }
            }}
            panelClassName="h-full w-full max-w-none bg-[#FBFBFB]"
            messageId={citationPanelPayload.messageId}
            content={citationPanelPayload.content}
            webContent={citationPanelPayload.webContent}
            citations={citationPanelPayload.citations}
            referenceItems={citationPanelPayload.referenceItems}
            initialDocumentPreview={citationPanelPayload.initialDocumentPreview}
            desktopPreviewVariant="standard"
          />
        </div>
      </div>
    );
  }, [
    citationPanelOpen,
    citationPanelPayload,
    handleCloseCitationPanel,
    inlineCitationPortalReady,
    isCitationMobile,
    isPhoneViewport,
    contentWidth,
    desktopView,
    useInlineCitationPanel,
    usePortaledInlineCitationPanel,
  ]);

  return {
    activeCitationMessageId: citationPanelOpen
      ? (citationPanelPayload?.messageId ?? null)
      : null,
    citationPanelElement,
    onOpenCitationPanel: handleOpenCitationPanel,
    // Imperative close, for the host view to call on KeepAlive deactivate: the
    // overlay / mobile tiers portal the panel to <body>, so it survives the
    // host being cached and would otherwise float over the tab the user switched to.
    closeCitationPanel: handleCloseCitationPanel,
  };
}
