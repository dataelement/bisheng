import { HoverCard, HoverCardTrigger, HoverCardContent, HoverCardPortal } from "~/components/ui/HoverCard";
import { useState, type ReactNode } from "react";
import { cn } from "~/utils";

interface ChannelSwitcherProps {
  /** Current channel display name. */
  channelName: string;
  /** Channel info shown in a tooltip when hovering the title. */
  infoContent?: ReactNode;
  /** Channel-level actions pinned at the row's right edge. */
  rightSlot?: ReactNode;
  /** Center the title on the pane's absolute midpoint (browse mode, no
   *  article open). When false, it centers between its flex neighbours instead
   *  (reading mode, where the narrowed pane needs exact-truncation).
   *  In absolute mode the caller's header row must be the positioned ancestor
   *  (`relative`): the title then centers on the whole row — including the back
   *  button that sits left of this component — instead of on this box alone. */
  absoluteCenterTitle?: boolean;
}

// Serif stack for the channel-name title. Songti SC (iOS/macOS) / SimSun 宋体 (Windows) /
// Noto Serif CJK (Android & Linux), ending in the generic `serif` keyword so any device
// without a named family still falls back to its system serif rather than sans-serif.
export const SERIF_FONT_STACK =
  '"Songti SC", STSong, "SimSun", "Noto Serif CJK SC", "Noto Serif SC", "Source Han Serif SC", serif';

/** PC channel header: centered channel-name title with an info card and channel-level actions. */
export function ChannelSwitcher({
  channelName,
  infoContent,
  rightSlot,
  absoluteCenterTitle = false,
}: ChannelSwitcherProps) {
  const [infoOpen, setInfoOpen] = useState(false);

  return (
    <div
      className={cn(
        "flex h-10 w-full min-w-0 items-center gap-6",
        // Absolute mode deliberately does NOT establish a containing block: the title
        // anchors to the caller's row so it lands on the pane's true midpoint.
        !absoluteCenterTitle && "relative",
      )}
    >
      {/* Channel-name title. Info tooltip is scoped to the name; the name itself
                is not clickable.
                Two centering modes (per design):
                - pane full width (no article open): ABSOLUTE center of the header row
                  (= the content pane's midpoint), clamped so it still cannot overlap
                  the side groups;
                - article detail open (narrow pane): a flex sibling with 24px gaps that
                  truncates to exactly the space its neighbours leave. */}
      <div
        className={cn(
          absoluteCenterTitle
            ? "pointer-events-none absolute left-1/2 top-1/2 flex max-w-[clamp(96px,calc(100%-480px),600px)] -translate-x-1/2 -translate-y-1/2"
            : "flex min-w-0 flex-1 justify-center",
        )}
      >
        <HoverCard
          openDelay={100}
          closeDelay={100}
          open={Boolean(infoContent) && infoOpen}
          onOpenChange={setInfoOpen}
        >
          <HoverCardTrigger asChild>
            <span
              tabIndex={0}
              className="pointer-events-auto max-w-full truncate text-[32px] font-bold leading-[40px] text-text-1"
              style={{ fontFamily: SERIF_FONT_STACK }}
              onMouseEnter={() => setInfoOpen(true)}
              onMouseLeave={() => setInfoOpen(false)}
            >
              {channelName}
            </span>
          </HoverCardTrigger>
          <HoverCardPortal>
            <HoverCardContent
              side="bottom"
              align="center"
              className="rounded-lg w-[240px] max-w-md bg-white px-3 py-2 text-gray-800 shadow-popup"
            >
              {infoContent}
            </HoverCardContent>
          </HoverCardPortal>
        </HoverCard>
      </div>
      {absoluteCenterTitle ? <div className="min-w-0 flex-1" aria-hidden /> : null}
      {/* Channel-level actions (share / ⋯) sit on the header row's right edge, so the
                absolute-centered title keeps a real 24px gap to them and never slides under. */}
      {rightSlot ? <div className="flex shrink-0 items-center gap-3">{rightSlot}</div> : null}
    </div>
  );
}
