import { resolveUserAvatarUrl } from "@bisheng/identity";
import { Badge } from "@bisheng/ui";
import { useId } from "react";
import type { Channel } from "~/api/channels";
import { useLocalize } from "~/hooks";
import { DemoTag } from "~/mock/demo/DemoTag";
import { formatTimeCard } from "~/pages/knowledge/knowledgeUtils";
import { cn } from "~/utils";
import { ChannelFlatCard, ChannelSourceAvatars } from "./ChannelFlatCard";
import { ChannelHomeCreator } from "./ChannelHomeCreator";

import { useChannelCardDetail } from "./hooks/useChannelCardDetail";

interface ChannelInfoCardProps {
    channel: Channel;
    onSelect: (channel: Channel) => void;
    className?: string;
    /** Used only when the list and detail responses both omit the creator. */
    fallbackCreator?: { name?: string | null; avatar?: string | null };
}

export function ChannelInfoCard({ channel, onSelect, className, fallbackCreator }: ChannelInfoCardProps) {
    const localize = useLocalize();
    const titleId = useId();
    const creator = channel.creator?.trim();
    const timestamp = channel.updatedAt || channel.createdAt;
    const { cardRef, detail, description } = useChannelCardDetail(
        channel, !creator || (channel.sourcePreviews === undefined && channel.source_list?.length !== 0),
    );

    const sources = channel.sourcePreviews ?? detail?.source_infos
        ?.filter((source) => source.source_name !== "Unknown" || source.source_type || source.source_icon)
        .map((source) => ({
            id: source.id,
            source_name: source.source_name || source.name || "",
            source_icon: source.source_icon || source.icon,
        }));
    const detailCreator = detail?.creator_name?.trim();
    const creatorName = creator || (detailCreator === "Unknown" ? undefined : detailCreator) || fallbackCreator?.name?.trim();
    const creatorAvatar = channel.creatorAvatar || (
        detail?.creator_avatar ? resolveUserAvatarUrl(detail.creator_avatar, __APP_ENV__.BASE_URL) : undefined
    ) || fallbackCreator?.avatar;

    return (
        <ChannelFlatCard channelId={channel.id} tooltip={channel.name} titleId={titleId} articleRef={cardRef}
            className={className} onOpen={() => onSelect(channel)}>
            <div className="flex min-h-6 min-w-0 items-center gap-2">
                <h3 id={titleId} className="min-w-0 flex-1 truncate text-body font-medium text-text-1">{channel.name}</h3>
                {channel.unreadCount > 0 ? <Badge count={channel.unreadCount} className="shrink-0" /> : null}
                <DemoTag id={channel.id} className="shrink-0" />
                <ChannelSourceAvatars sources={sources} />
            </div>
            <p className={cn("line-clamp-2 min-h-[calc(2*var(--leading-body))] break-words text-body", description ? "text-text-3" : "text-text-4")}>
                {description || localize("com_subscription.home_card_no_description")}
            </p>
            <footer className="mt-auto flex min-h-6 min-w-0 items-center gap-2 text-caption text-text-2">
                <ChannelHomeCreator name={creatorName} avatar={creatorAvatar} />
                {timestamp ? (
                    <time dateTime={timestamp} className="ms-auto shrink-0 whitespace-nowrap tabular-nums text-text-3">
                        {formatTimeCard(timestamp)}
                    </time>
                ) : null}
            </footer>
        </ChannelFlatCard>
    );
}
