import type { RefObject } from "react";
import { useElementSize } from "~/hooks/useElementSize";
import { CHAT_PANEL_DOCK_MIN_WIDTH } from "../chatPanelDock";

/** The combined chat/panel region stays stable when a panel docks inside it. */
export function useChatSurfaceLayout(ref: RefObject<HTMLDivElement>) {
  const { width } = useElementSize(ref);
  return { contentWidth: width, isCompactLayout: width < CHAT_PANEL_DOCK_MIN_WIDTH };
}
