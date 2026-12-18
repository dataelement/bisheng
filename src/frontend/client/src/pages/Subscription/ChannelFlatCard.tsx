import { UserAvatar } from "@bisheng/ui";
import type { ReactNode, Ref } from "react";
import type { ChannelSourcePreview } from "~/api/channels";
import { cn } from "~/utils";
import { ChannelCoverTexture } from "./ChannelCoverTexture";
import styles from "./ChannelHomePage.module.css";

interface ChannelFlatCardProps {
    channelId: string;
    tooltip: string;
    titleId: string;
    onOpen?: () => void;
    articleRef?: Ref<HTMLElement>;
    className?: string;
    children: ReactNode;
}

export function ChannelFlatCard({ channelId, tooltip, titleId, onOpen, articleRef, className, children }: ChannelFlatCardProps) {
    // `channel-card` is the hook for the desktop dark surface in `desktop-cards.css`:
    // on #121212 the flat `fill-1` surface reads as no card at all, so the
    // workbench mixes it from the page colour instead.
    return (
        <article ref={articleRef} className={cn(styles.flatCard, "group/channel-card channel-card relative isolate flex min-w-0 flex-col gap-2 rounded-2xl bg-fill-1 p-4 hover:bg-fill-2 coarse-pointer:active:bg-fill-2", className)}>
            <ChannelCoverTexture channelId={channelId} />
            {onOpen ? (
                <button type="button" aria-labelledby={titleId} title={tooltip} onClick={onOpen}
                    className="absolute inset-0 z-[1] cursor-pointer rounded-[inherit] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-text-2" />
            ) : null}
            {children}
        </article>
    );
}

interface ChannelSourceAvatarsProps {
    sources?: ChannelSourcePreview[];
    className?: string;
}

export function ChannelSourceAvatars({ sources, className }: ChannelSourceAvatarsProps) {
    if (!sources?.length) return null;
    return (
        <div className={cn("flex shrink-0 -space-x-2", className)}>
            {sources.slice(0, 3).map((source) => (
                <span key={source.id} role="img" aria-label={source.source_name}>
                    <UserAvatar name={source.source_name} src={source.source_icon}
                        className="size-6 border-2 border-fill-1 group-hover/channel-card:border-fill-2 coarse-pointer:group-active/channel-card:border-fill-2"
                        fallbackClassName="text-caption-sm" />
                </span>
            ))}
        </div>
    );
}
