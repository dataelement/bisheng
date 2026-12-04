import { Lock } from "lucide-react";
import { useId } from "react";
import { Button } from "@bisheng/ui";
import type { ChannelSourcePreview } from "~/api/channels";
import { cn } from "~/utils";
import { useLocalize } from "~/hooks";
import { ChannelFlatCard, ChannelSourceAvatars } from "./Subscription/ChannelFlatCard";

interface ChannelSquareCardProps {
  channelId: string;
  title: string;
  description: string;
  sources: ChannelSourcePreview[];
  articleCount: number;
  subscriberCount: number;
  /** A rejected application is not a state of its own — it maps back to "join",
   *  since the user may apply again. */
  status: "join" | "joined" | "pending" | "private";
  visibility?: "public" | "private" | "review";
  isHighlighted?: boolean;
  onAction?: () => void;
  onPreview?: () => void;
}

export function ChannelSquareCard({
  channelId, title, description, sources, articleCount, subscriberCount, status, visibility,
  isHighlighted = false, onAction, onPreview,
}: ChannelSquareCardProps) {
  const localize = useLocalize();
  const titleId = useId();

  const getButtonConfig = () => {
    switch (status) {
      case "joined":
        return { text: localize("com_subscription.subscribed"), disabled: true };
      case "pending":
        return { text: localize("pending"), disabled: true };
      case "private":
        return { text: localize("private"), disabled: true };
      default:
        return { text: localize("subscribe"), disabled: false };
    }
  };

  const buttonConfig = getButtonConfig();
  const isPrivateOrReview =
    visibility === "private" || visibility === "review" || status === "private";
  const lock = isPrivateOrReview ? <Lock className="size-3.5 shrink-0 text-text-3" aria-hidden /> : null;
  const counts = (
    <>
      <span className="whitespace-nowrap">{articleCount}{localize("com_subscription.articles")}</span>
      <span className="whitespace-nowrap">{subscriberCount}{localize("com_ui_subscription")}</span>
    </>
  );

  return (
    <ChannelFlatCard channelId={channelId} tooltip={description || title} titleId={titleId} onOpen={onPreview}
      className={isHighlighted ? "ring-1 ring-blue-500" : undefined}>
      <div className="flex min-h-6 min-w-0 items-center gap-2">
        <div className="flex min-w-0 flex-1 items-center gap-1">
          <h3 id={titleId} className="min-w-0 truncate text-body font-medium text-text-1">{title}</h3>
          {lock}
        </div>
        <Button type="button" color="default" variant={buttonConfig.disabled ? "filled" : "outlined"} size="small"
          disabled={buttonConfig.disabled} className="z-[2] shrink-0" onClick={onAction}>
          {buttonConfig.text}
        </Button>
      </div>
      <p className={cn("line-clamp-2 min-h-[calc(2*var(--leading-body))] break-words text-body", description ? "text-text-3" : "text-text-4")}>
        {description || localize("com_subscription.home_card_no_description")}
      </p>
      <footer className="mt-auto flex min-h-6 min-w-0 flex-wrap items-center gap-2 text-caption text-text-2">
        <div className="flex min-w-0 grow basis-[min-content] flex-wrap items-center gap-x-2.5">{counts}</div>
        <ChannelSourceAvatars sources={sources} className="ms-auto" />
      </footer>
    </ChannelFlatCard>
  );
}
