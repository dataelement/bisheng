import {
  Button,
  Dropdown,
  DropdownItem,
  Tag,
  Tooltip as SharedTooltip,
  TooltipProvider as SharedTooltipProvider,
} from "@bisheng/ui";
import { motion } from "framer-motion";
import { DemoTag } from "~/mock/demo/DemoTag";
import type { AppItem } from "~/@types/app";
import AppAvator from "~/components/Avator";

import { useLocalize, useMediaQuery } from "~/hooks";
import { cn } from "~/utils";
import { MoreVertical } from "lucide-react";
import { appTypeLabelKey, EXTERNAL_APP_FLOW_TYPE, HOSTED_APP_FLOW_TYPE } from "../appTypes";
import { useLazyAppSharePermission } from "../hooks/useLazyAppSharePermission";
import { appCardSurfaceClassName } from "./appCardStyles";

/**
 * The knowledge-space pin, copied 1:1 from
 * `pages/knowledge/home/vnext/assets/{Clip,clip-2,clip-2-hover}.svg`: solid when
 * pinned, a half-opacity outline when not, and that outline turns opaque while
 * the pin itself is hovered. Same 20px viewBox, same 1.6 stroke.
 */
const PIN_PATH =
  "M2.92643 7.15518C4.24563 5.83662 5.81333 5.8731 7.51733 6.80706L13.8883 3.27764L13.5277 0.799805L19.1846 6.45369L16.7111 6.09898L13.1742 12.461C14.0659 14.2788 14.1451 15.731 12.8259 17.0495C12.8259 17.0495 10.6958 14.9205 8.93683 13.1624L0.799805 19.175L6.79738 11.0241C5.03838 9.26603 2.92643 7.15518 2.92643 7.15518Z";

function AppPinGlyph({ pinned }: { pinned: boolean }) {
  return (
    <svg
      viewBox="0 0 20 20"
      aria-hidden="true"
      className={cn("size-3 shrink-0 transition-opacity", !pinned && "opacity-50 group-hover/pin:opacity-100")}
    >
      <path
        d={PIN_PATH}
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
        fill={pinned ? "currentColor" : "none"}
      />
    </svg>
  );
}

interface AgentCardProps {
  agent: AppItem;
  /** Pin is optional — surfaces without a pin concept (e.g. the app square) omit it. */
  isPinned?: boolean;
  onTogglePin?: (agent: AppItem) => void;
  onStartChat: (agent: AppItem) => void;
  openLabel?: string;
  onShare?: (agent: AppItem) => void;
  /** Recheck hosted sharing after a list refresh without remounting the animated card. */
  listSeq?: number;
  /**
   * Layout-animation token, the knowledge-space card's contract: the grid passes
   * the visible ids joined, and a card glides to its new slot when that token
   * changes (type-tab switch, pin, reorder). Undefined turns the animation off.
   */
  layoutOrder?: string;
  /** Per-card stagger, so a row of cards does not all start at the same instant. */
  layoutDelay?: number;
}

export function AgentCard({
  agent,
  isPinned = false,
  onTogglePin,
  onStartChat,
  onShare,
  listSeq,
  layoutOrder,
  layoutDelay = 0,
}: AgentCardProps) {
  const localize = useLocalize();
  const isMobileCard = useMediaQuery("(max-width: 576px)");
  const canHover = useMediaQuery("(hover: hover) and (pointer: fine)");
  // The card keeps one shape at every width: kind tag bottom-left, actions
  // bottom-right. On a hover-capable pointer the actions stay hidden until the
  // card is hovered; touch and narrow cards show them outright, because a
  // hidden action there is an unreachable one.
  const revealActionsOnHover = !isMobileCard && canHover;
  const { canShare: hasSharePermission, ensureSharePermission } = useLazyAppSharePermission(agent, canHover, listSeq);
  const canShare = !!onShare && hasSharePermission;
  // Only render pin affordances when a toggle handler is supplied.
  const showPin = typeof onTogglePin === "function";
  // Hosted applications (flow_type 35) are not conversational — they open a web
  // surface at `/apps/{slug}`. Their primary action says "enter app", not "start chat".
  const primaryActionLabel =
    agent.flow_type === EXTERNAL_APP_FLOW_TYPE ? localize("com_app.external_open") :
    agent.flow_type === HOSTED_APP_FLOW_TYPE ? localize("com_app_enter_app") : localize("com_app_start_chat");
  const typeLabelKey = appTypeLabelKey(agent.flow_type);
  // Whitespace-only copy counts as "no description", same as the knowledge card.
  const description = agent.description?.trim() ?? "";

  const handleShare = () => {
    if (canShare) onShare?.({ ...agent, can_share: true });
  };

  // Card actions — rendered once, reused for the hover state and the
  // always-visible fallback. A narrow card cannot fit both buttons, so its
  // share action lives in the corner overflow menu instead.
  const actionButtons = (
    <>
      {canShare && !isMobileCard ? (
        <Button
          size="small"
          color="default"
          variant="outlined"
          onClick={(e) => {
            e.stopPropagation();
            handleShare();
          }}
        >
          {localize("com_app_share_app")}
        </Button>
      ) : null}
      <Button
        data-testid="app-card-start"
        size="small"
        color="primary"
        variant="solid"
        onClick={(e) => {
          e.stopPropagation();
          onStartChat(agent);
        }}
      >
        {primaryActionLabel}
      </Button>
    </>
  );

  const surfaceClassName = cn(
    appCardSurfaceClassName,
    // 140px is the card height: a 38px icon row, a one-line description and a
    // 24px action row fit inside it. The description is one line by design —
    // two 14px lines plus their margins do not fit, so long copy clamps with an
    // ellipsis instead of growing the card.
    "group/card relative flex h-[140px] cursor-pointer flex-col overflow-hidden transition-colors hover:bg-fill-2",
  );
  const handleClick = () => onStartChat(agent);
  const handleMouseEnter = () => {
    if (canHover && onShare) void ensureSharePermission();
  };

  const content = (
    <>
      {/* Header: app icon and name on one line, pin / overflow at the corner. */}
      <div className="flex w-full min-w-0 items-center gap-2">
        <AppAvator
          className="size-[38px] shrink-0 rounded-xl"
          logoInset
          url={agent.logo}
          id={agent.id as any}
          flowType={String(agent.flow_type)}
        />
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <p className="min-w-0 truncate text-body font-medium text-text-1" title={agent.name}>
            {agent.name}
          </p>
          {/* Hosted applications only. A stopped application keeps its card on
              purpose: removing it is indistinguishable, to the user, from having
              lost access to it. */}
          {agent.app_state === "stopped" ? (
            <Tag size="small" className="shrink-0">
              {localize("com_app_state_stopped")}
            </Tag>
          ) : null}
          <DemoTag id={agent.id} className="shrink-0" />
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {/* A narrow card has no room for the pin button, so it only reports
              the pinned state; the overflow menu below is what toggles it. */}
          {isMobileCard && showPin && isPinned ? (
            <span
              className="inline-flex size-[26px] items-center justify-center rounded-lg p-0.5 text-text-3"
              aria-label={localize("com_app_unpin_tooltip")}
            >
              <AppPinGlyph pinned />
            </span>
          ) : null}
          {!isMobileCard && showPin ? (
            <SharedTooltipProvider delayDuration={200}>
              <SharedTooltip
                content={isPinned ? localize("com_app_unpin_tooltip") : localize("com_app_pin_tooltip")}
              >
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onTogglePin?.(agent);
                  }}
                  className={cn(
                    // The knowledge-space pin: a 26px hit area around a 12px glyph,
                    // coloured from the secondary text token, no background or border.
                    "group/pin inline-flex size-[26px] shrink-0 cursor-pointer items-center justify-center rounded-lg p-0.5 text-text-3 transition-opacity",
                    // Revealed by the card's hover, or by its OWN keyboard focus —
                    // never by the card's focus-within: a mouse click on the pin
                    // leaves focus on it, and a card-wide focus rule kept the whole
                    // action row open until the user clicked somewhere else.
                    isPinned
                      ? "opacity-100"
                      : revealActionsOnHover
                        ? "pointer-events-none opacity-0 group-hover/card:pointer-events-auto group-hover/card:opacity-100 focus-visible:pointer-events-auto focus-visible:opacity-100"
                        : "pointer-events-auto opacity-100",
                  )}
                  aria-label={isPinned ? localize("com_app_unpin_tooltip") : localize("com_app_pin_tooltip")}
                >
                  <AppPinGlyph pinned={isPinned} />
                </button>
              </SharedTooltip>
            </SharedTooltipProvider>
          ) : null}

          {/* Narrow cards cannot fit both footer actions, so the overflow menu
              keeps pin and share reachable. */}
          {isMobileCard && (showPin || canShare) ? (
            // The menu is portaled, but its clicks still bubble through the
            // React tree to the card — stop them here.
            <span className="contents" onClick={(e) => e.stopPropagation()}>
              <Dropdown
                align="end"
                menu={
                  <>
                    {showPin ? (
                      <DropdownItem onSelect={() => onTogglePin?.(agent)}>
                        {isPinned ? localize("com_app_unpin_tooltip") : localize("com_app_pin_tooltip")}
                      </DropdownItem>
                    ) : null}
                    {canShare ? (
                      <DropdownItem onSelect={handleShare}>{localize("com_app_share_app")}</DropdownItem>
                    ) : null}
                  </>
                }
              >
                <button
                  type="button"
                  onClick={(e) => e.stopPropagation()}
                  className="inline-flex size-6 items-center justify-center rounded-md text-text-3 hover:bg-fill-2"
                  aria-label={localize("com_workbench_sidebar.more")}
                >
                  <MoreVertical className="size-4" />
                </button>
              </Dropdown>
            </span>
          ) : null}
        </div>
      </div>

      {/* Description — one line, 8px above and 12px below; longer copy truncates.
          Colours follow the knowledge-space card: a real description is
          secondary text, the "no description" placeholder is one step lighter. */}
      <p
        className={cn(
          "app-card-description mt-2 mb-3 truncate text-body",
          // The desktop dark surface re-colours these two classes (desktop-cards.css);
          // elsewhere they resolve to the knowledge card's text-3 / text-4 pair.
          description ? "text-text-3" : "app-card-description-empty text-text-4",
        )}
        title={description || undefined}
      >
        {description || localize("com_app_no_description_placeholder")}
      </p>

      {/* Footer: kind tag bottom-left, actions bottom-right. The row is always
          reserved, so revealing the actions never moves the card. */}
      <div className="mt-auto flex w-full min-w-0 items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          {typeLabelKey ? (
            <Tag size="small" className="shrink-0">
              {localize(typeLabelKey)}
            </Tag>
          ) : null}
        </div>
        <div
          className={cn(
            "flex shrink-0 items-center gap-2",
            // `focus-within` is scoped to this row, not to the card: tabbing into
            // 分享应用 / 开始对话 reveals them, while pinning (a button outside this
            // row) no longer leaves them on screen.
            revealActionsOnHover
              ? "pointer-events-none opacity-0 transition-opacity group-hover/card:pointer-events-auto group-hover/card:opacity-100 focus-within:pointer-events-auto focus-within:opacity-100"
              : "pointer-events-auto opacity-100",
          )}
        >
          {actionButtons}
        </div>
      </div>
    </>
  );

  // Same motion contract as the knowledge-space card: position-only layout
  // animation, no mount animation (`initial={false}`), 0.6s on the same easing.
  if (layoutOrder === undefined) {
    return (
      <div data-testid="app-card" className={surfaceClassName} onClick={handleClick} onMouseEnter={handleMouseEnter}>
        {content}
      </div>
    );
  }
  return (
    <motion.div
      data-testid="app-card"
      className={surfaceClassName}
      layout="position"
      layoutDependency={layoutOrder}
      initial={false}
      transition={{ layout: { duration: 0.6, delay: layoutDelay, ease: [0.22, 1, 0.36, 1] } }}
      onClick={handleClick}
      onMouseEnter={handleMouseEnter}
    >
      {content}
    </motion.div>
  );
}
