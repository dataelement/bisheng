import { resolveUserAvatarUrl } from "@bisheng/identity";
import { Badge } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import pLimit from "p-limit";
import { useEffect, useId, useRef, useState } from "react";
import { getChannelDetailApi, type Channel } from "~/api/channels";
import { useLocalize } from "~/hooks";
import { DemoTag } from "~/mock/demo/DemoTag";
import { isDemoId } from "~/mock/demo/ids";
import { formatTimeCard } from "~/pages/knowledge/knowledgeUtils";
import { cn } from "~/utils";
import { ChannelFlatCard, ChannelSourceAvatars } from "./ChannelFlatCard";
import { ChannelHomeCreator } from "./ChannelHomeCreator";

const limitDetailLookups = pLimit(4);

interface FollowedChannelCardProps {
    channel: Channel;
    onSelect: (channel: Channel) => void;
}

export function FollowedChannelCard({ channel, onSelect }: FollowedChannelCardProps) {
    const localize = useLocalize();
    const titleId = useId();
    const cardRef = useRef<HTMLElement>(null);
    const [visible, setVisible] = useState(false);
    const creator = channel.creator?.trim();
    const description = channel.description?.trim();
    const timestamp = channel.updatedAt || channel.createdAt;
    const needsDetail = !isDemoId(channel.id) && (
        !creator || (channel.sourcePreviews === undefined && channel.source_list?.length !== 0)
    );

    // One visibility-gated read supplies both fields on older list responses.
    useEffect(() => {
        const card = cardRef.current;
        if (!card || !needsDetail || visible) return;
        if (typeof IntersectionObserver === "undefined") {
            setVisible(true);
            return;
        }
        const observer = new IntersectionObserver(([entry]) => {
            if (entry.isIntersecting) {
                setVisible(true);
                observer.disconnect();
            }
        });
        observer.observe(card);
        return () => observer.disconnect();
    }, [needsDetail, visible]);

    const { data: detail } = useQuery({
        queryKey: ["channelHomeDetail", channel.id, channel.source_list],
        enabled: needsDetail && visible,
        queryFn: ({ signal }) => limitDetailLookups(async () => {
            if (signal?.aborted) return null;
            return getChannelDetailApi(channel.id, {
                signal, showError: false, skip403Redirect: true, skipMaintenance: true,
            });
        }),
        retry: false,
        refetchOnWindowFocus: false,
        staleTime: 5 * 60_000,
    });

    const sources = channel.sourcePreviews ?? detail?.source_infos
        ?.filter((source) => source.source_name !== "Unknown" || source.source_type || source.source_icon)
        .map((source) => ({
            id: source.id,
            source_name: source.source_name || source.name || "",
            source_icon: source.source_icon || source.icon,
        }));
    const detailCreator = detail?.creator_name?.trim();
    const creatorName = creator || (detailCreator === "Unknown" ? undefined : detailCreator);
    const creatorAvatar = channel.creatorAvatar || (
        detail?.creator_avatar ? resolveUserAvatarUrl(detail.creator_avatar, __APP_ENV__.BASE_URL) : undefined
    );

    return (
        <ChannelFlatCard channelId={channel.id} tooltip={channel.name} titleId={titleId} articleRef={cardRef}
            onOpen={() => onSelect(channel)}>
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
