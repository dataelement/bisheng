import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { WorkbenchMenuButton } from "~/layouts/WorkbenchMenuButton";
import { Badge, Button } from "@bisheng/ui";
import { Filled, Outlined } from "bisheng-icons";
import { useId, type ReactNode } from "react";
import type { Channel } from "~/api/channels";
import { MODULE_HOME_BODY, MODULE_HOME_COLUMN, MODULE_HOME_FRAME, MODULE_HOME_GROUPS, ModuleHomeHeader } from "~/components/ModuleHome";
import { useLocalize, usePrefersMobileLayout, useWorkbenchMenuNames } from "~/hooks";
import { useAuthContext } from "~/hooks/AuthContext";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import useMediaQuery from "~/hooks/useMediaQuery";
import { DemoTag } from "~/mock/demo/DemoTag";
import { isDemoId } from "~/mock/demo/ids";
import { cn } from "~/utils";
import { ChannelCoverTexture } from "./ChannelCoverTexture";
import { ChannelHomeCreator } from "./ChannelHomeCreator";
import { FollowedChannelCard } from "./FollowedChannelCard";
import { SetupGuideBanner } from "./SubscriptionSetupGuide";
import { useChannelCardDetail } from "./hooks/useChannelCardDetail";
import styles from "./ChannelHomePage.module.css";

interface ChannelHomePageProps {
    createdChannels: Channel[];
    subscribedChannels: Channel[];
    followedEmptyState: ReactNode;
    onChannelSelect: (channel: Channel) => void;
    onCreateChannel: () => void;
    onGoSquare: () => void;
    onOpenMobileNav?: () => void;
}

interface ChannelCardProps {
    channel: Channel;
    creatorName?: string | null;
    creatorAvatar?: string | null;
    onSelect: (channel: Channel) => void;
}

function ChannelCard({ channel, creatorName, creatorAvatar, onSelect }: ChannelCardProps) {
    const localize = useLocalize();
    const titleId = useId();
    const { cardRef, description } = useChannelCardDetail(channel);
    return (
        <article ref={cardRef} className={cn(styles.card, "relative flex aspect-square min-h-0 min-w-0 flex-col rounded-3xl")}>
            <button type="button" aria-labelledby={titleId} title={channel.name} onClick={() => onSelect(channel)}
                className={cn(styles.openChannel, "absolute inset-0 z-[1] cursor-pointer rounded-[inherit] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-text-2")} />
            <div className={cn(styles.book, "pointer-events-none relative flex min-w-0 flex-1 flex-col rounded-[inherit]")}>
                <span className={styles.leaf} aria-hidden />
                <span className={styles.leaf} aria-hidden />
                <span className={styles.leaf} aria-hidden />
                <div className={cn(styles.cover, "relative flex min-w-0 flex-1 flex-col gap-2 rounded-[inherit] p-4")}>
                    <ChannelCoverTexture channelId={channel.id} />
                    <div className="flex min-h-6 min-w-0 items-center gap-2">
                        <h3 id={titleId} className="min-w-0 truncate text-body font-medium text-text-1">{channel.name}</h3>
                        {channel.unreadCount > 0 ? <Badge count={channel.unreadCount} className="shrink-0" /> : null}
                        <DemoTag id={channel.id} className="shrink-0" />
                    </div>
                    <p className={cn("line-clamp-2 min-h-[calc(2*var(--leading-body))] break-words text-body", description ? "text-text-3" : "text-text-4")}>
                        {description || localize("com_subscription.home_card_no_description")}
                    </p>
                    <footer className="mt-auto flex min-h-6 min-w-0 items-center text-caption text-text-2">
                        <ChannelHomeCreator name={creatorName} avatar={creatorAvatar} />
                    </footer>
                </div>
            </div>
        </article>
    );
}

/**
 * Shows the user's created and followed channels. Users with no channels see
 * ChannelDiscoveryHome instead.
 */
export function ChannelHomePage({
    createdChannels,
    subscribedChannels,
    followedEmptyState,
    onChannelSelect,
    onCreateChannel,
    onGoSquare,
    onOpenMobileNav,
}: ChannelHomePageProps) {
    const localize = useLocalize();
    const menuNames = useWorkbenchMenuNames();
    const { data: bsConfig } = useGetBsConfig();
    const isMobile = usePrefersMobileLayout();
    const { user } = useAuthContext();
    const { capabilities } = useClientEnvironment();
    const hostOwnsHeader = capabilities?.hasHostChatHeader === true;
    const isSingleMobileColumn = useMediaQuery("(max-width: 575px)");

    const sections = [
        {
            key: "created",
            title: localize("com_subscription.created_by_me"),
            icon: Filled.Person,
            channels: createdChannels,
            gridClassName: isMobile ? styles.mobileCreatedGrid : "gap-6 grid-cols-[repeat(auto-fill,minmax(min(100%,172px),1fr))]",
            action: (
                <Button type="button" color="default" variant="text" className="shrink-0" onClick={onCreateChannel}>
                    <Outlined.Plus aria-hidden />
                    {localize("com_subscription.create_channel")}
                </Button>
            ),
        },
        {
            key: "subscribed",
            title: localize("com_subscription.followed_by_me"),
            icon: Filled.Rss,
            channels: subscribedChannels,
            gridClassName: cn("gap-6", isMobile ? isSingleMobileColumn ? "grid-cols-1" : "grid-cols-2" : "grid-cols-3"),
            action: (
                <Button type="button" color="default" variant="text" className="shrink-0" onClick={onGoSquare}>
                    {localize("com_subscription.go_to_square")}
                    <Outlined.ArrowRight aria-hidden />
                </Button>
            ),
        },
    ] as const;

    return (
        // Keep the bottom spacing inside the scroll area so cards reach the viewport edge.
        <div className={cn(
            MODULE_HOME_FRAME, "bg-bg-page pb-0 min-[768px]:pb-0 [--module-page-bottom-spacing:0px]",
            isMobile && "px-0 py-0",
        )}>
            {isMobile ? (
                !hostOwnsHeader && (
                    <header className="w-full shrink-0 bg-bg-page pt-[calc(env(safe-area-inset-top,0px)+8px)]">
                        <div className="relative flex h-11 items-center px-4">
                            <WorkbenchMenuButton
                                type="button"
                                aria-label={localize("com_nav_open_sidebar")}
                                onClick={onOpenMobileNav}
                                className="workbench-menu-trigger relative inline-flex size-5 shrink-0 items-center justify-center text-text-1"
                            >
                                <Outlined.SidebarMenu className="size-5" />
                            </WorkbenchMenuButton>
                            <h1 className="pointer-events-none absolute left-1/2 max-w-[calc(100%-112px)] -translate-x-1/2 truncate text-h4 font-medium text-text-1">{menuNames.channel}</h1>
                        </div>
                    </header>
                )
            ) : (
                <ModuleHomeHeader title={menuNames.channel} />
            )}
            <div className={cn(
                MODULE_HOME_BODY, "scroll-on-scroll flex min-h-0 w-full flex-1 flex-col items-center overflow-y-auto",
                !isMobile && "pb-8 [html[data-bisheng-surface=desktop]_&]:pb-12",
            )}>
                <div className={cn(
                    MODULE_HOME_COLUMN, MODULE_HOME_GROUPS, "flex min-w-0 flex-col gap-8 pt-4",
                    isMobile ? "px-4 pb-[calc(env(safe-area-inset-bottom,0px)+12px)]" : "pb-3",
                )}>
                    <SetupGuideBanner url={bsConfig?.subscription?.setup_guide_url} />
                    {sections.map((section) => (
                        <section key={section.key} className="flex flex-col gap-3">
                            <header className="flex min-w-0 items-center justify-between gap-2">
                                <h2 className="flex min-w-0 items-center gap-2 text-body font-medium text-text-2/[0.85]">
                                    <section.icon aria-hidden className="size-4 shrink-0" />
                                    <span className="truncate">{section.title}</span>
                                </h2>
                                {section.action}
                            </header>
                            {section.channels.length > 0 ? (
                                <div className={cn("grid", section.gridClassName)}>
                                    {section.channels.map((channel) => {
                                        if (section.key === "subscribed") {
                                            return <FollowedChannelCard key={channel.id} channel={channel} onSelect={onChannelSelect} />;
                                        }
                                        const ownChannel = !isDemoId(channel.id);
                                        return (
                                            <ChannelCard key={channel.id} channel={channel}
                                                creatorName={channel.creator || (ownChannel ? user?.username : undefined)}
                                                creatorAvatar={channel.creatorAvatar || (ownChannel ? user?.avatar : undefined)}
                                                onSelect={onChannelSelect} />
                                        );
                                    })}
                                </div>
                            ) : section.key === "subscribed" ? followedEmptyState : (
                                <div className="flex h-24 items-center justify-center text-body text-text-3">
                                    {localize("com_subscription.no_data")}
                                </div>
                            )}
                        </section>
                    ))}
                </div>
            </div>
        </div>
    );
}
