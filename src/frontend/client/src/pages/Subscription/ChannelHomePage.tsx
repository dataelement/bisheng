import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { WorkbenchMenuButton } from "~/layouts/WorkbenchMenuButton";
import { Button } from "@bisheng/ui";
import { Filled, Outlined } from "bisheng-icons";
import type { ReactNode } from "react";
import type { Channel } from "~/api/channels";
import { MODULE_HOME_BODY, MODULE_HOME_COLUMN, MODULE_HOME_FRAME, MODULE_HOME_GROUPS, ModuleHomeHeader } from "~/components/ModuleHome";
import { useLocalize, usePrefersMobileLayout, useWorkbenchMenuNames } from "~/hooks";
import { useAuthContext } from "~/hooks/AuthContext";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import useMediaQuery from "~/hooks/useMediaQuery";
import { isDemoId } from "~/mock/demo/ids";
import { cn } from "~/utils";
import { ChannelInfoCard } from "./ChannelInfoCard";
import { SetupGuideBanner } from "./SubscriptionSetupGuide";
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
    const gridClassName = cn("gap-6", isMobile ? (isSingleMobileColumn ? "grid-cols-1" : "grid-cols-2") : "grid-cols-3");

    const sections = [
        {
            key: "created",
            title: localize("com_subscription.created_by_me"),
            icon: Filled.Person,
            channels: createdChannels,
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
                    {sections.map((section, index) => (
                        <section key={section.key} className="flex flex-col gap-3">
                            <header className={cn(
                                "flex min-w-0 items-center justify-between gap-2",
                                index === 0 && styles.firstSectionHeader,
                            )}>
                                <h2 className="flex min-w-0 items-center gap-2 text-body font-medium text-text-2/[0.85]">
                                    <section.icon aria-hidden className="size-4 shrink-0" />
                                    <span className="truncate">{section.title}</span>
                                </h2>
                                {section.action}
                            </header>
                            {section.channels.length > 0 ? (
                                <div className={cn("grid", gridClassName)}>
                                    {section.channels.map((channel) => {
                                        const isCreated = section.key === "created";
                                        const ownChannel = isCreated && !isDemoId(channel.id);
                                        return <ChannelInfoCard key={channel.id} channel={channel} onSelect={onChannelSelect}
                                            className={isCreated ? styles.createdFlatCard : undefined}
                                            fallbackCreator={ownChannel ? { name: user?.username, avatar: user?.avatar } : undefined} />;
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
