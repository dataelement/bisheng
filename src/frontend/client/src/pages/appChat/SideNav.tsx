import { SidebarRowsSkeleton } from '~/components/SidebarRowsSkeleton';
import { ApiRequestFailure } from '~/components/ApiRequestFailure';
import { ChevronLeft } from 'lucide-react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useSetRecoilState, useRecoilValue } from 'recoil';
import { MobileSidebarHeader } from '~/components/Nav/MobileSidebarHeaderTabs';

import { useLocalize, usePrefersMobileLayout } from '~/hooks';
import { useGetBsConfig } from '~/hooks/queries/data-provider';
import { UserPopMenu } from '~/layouts/UserPopMenu';
import { SidebarSectionLabel } from '~/layouts/WorkbenchSidebar/SidebarSectionLabel';
import { AppInfoCard } from '~/pages/appChat/components/AppInfoCard';
import { AppSidebarConvoItem } from '~/pages/appChat/components/AppSidebarConvoItem';
import { useAppSidebar } from '~/pages/appChat/hooks/useAppSidebar';
import { sidebarVisibleState } from '~/pages/appChat/store/appSidebarAtoms';
import { currentChatState } from '~/pages/appChat/store/atoms';
import { resolveAppChatExitNavigateTarget } from '~/pages/appChat/appChatOrigin';
import { cn } from '~/utils';

interface SideNavProps {
    compactHeader: boolean;
    onOpenConversation?: () => void;
}

export function SideNav({ compactHeader, onOpenConversation }: SideNavProps) {
    const location = useLocation();
    const navigate = useNavigate();
    const { conversationId, fid: flowId, type: flowType } = useParams();

    const handleGoBack = () => {
        const target = resolveAppChatExitNavigateTarget(conversationId, location);
        navigate(target, { replace: target === '/apps' });
    };

    const localize = useLocalize();
    const isTabletOrMobile = usePrefersMobileLayout();
    const setSidebarVisible = useSetRecoilState(sidebarVisibleState);
    const { data: bsConfig } = useGetBsConfig();

    // Current conversation's app data
    const chatState = useRecoilValue(currentChatState);

    // Sidebar hook for conversation list and actions
    const {
        listError,
        retryConversations,
        loading,
        conversations,
        activeConversationId,
        switchConversation,
        createNewChat,
        shareApp,
        fetchConversations,
        refreshRenamedConversation,
        currentApp,
    } = useAppSidebar();

    // Fall back to `currentApp` (populated by AppChatEntry) when no chat is active —
    // e.g. right after deleting the last conversation, chatState is cleared but the
    // sidebar card should still show the app's name / logo / description.
    const flowData = chatState?.flow ?? currentApp;

    return (
        <div
            className={cn(
                "relative h-full w-full overflow-hidden bg-bg-page text-text-1 flex flex-col",
                isTabletOrMobile
                    ? "border-r-0 px-0 pb-0 pt-0 gap-0"
                    : "border-r border-border-base px-3 pb-2 pt-3 gap-4",
            )}
        >
            {compactHeader ? (
                <MobileSidebarHeader
                    logoSrc={bsConfig?.sidebarIcon?.image ? __APP_ENV__.BASE_URL + bsConfig.sidebarIcon.image : undefined}
                    onClose={() => setSidebarVisible(false)}
                />
            ) : (
                <div className="flex shrink-0 items-center gap-2">
                    <button
                        type="button"
                        onClick={handleGoBack}
                        className="flex size-8 shrink-0 items-center justify-center rounded-lg text-text-1 transition-colors hover:bg-fill-1"
                        aria-label={localize('com_ui_go_back')}
                    >
                        <ChevronLeft size={16} className="shrink-0" />
                    </button>
                    <span aria-hidden="true" className="h-4 w-px shrink-0 bg-fill-3" />
                    <span className="min-w-0 truncate text-body font-medium text-text-1">
                        {localize('com_app_chat_sidebar_title')}
                    </span>
                </div>
            )}

            {/* App card */}
            <div className={cn('shrink-0', compactHeader && 'px-2 pt-4 pb-6')}>
                <AppInfoCard app={flowData} actionSize="small" onShare={shareApp} onNewChat={() => {
                    createNewChat();
                    onOpenConversation?.();
                }} />
            </div>

            {/* Conversation list */}
            <div
                className={cn(
                    '-mx-1 flex min-h-0 flex-1 flex-col overflow-y-auto px-1 pb-5',
                    compactHeader && 'pt-3',
                )}
            >
                {listError ? <ApiRequestFailure error={listError} onRetry={retryConversations} /> : null}
                {loading && !listError && !conversations.length && (
                    <>
                        <SidebarSectionLabel>{localize('com_workbench_sidebar.conversations')}</SidebarSectionLabel>
                        <SidebarRowsSkeleton />
                    </>
                )}
                {conversations.length === 0 ? (!listError && !loading && (
                    <div className="flex flex-1 items-center justify-center min-h-[120px] px-0 py-6">
                        <p className="text-center text-[14px] leading-[19.5px] text-text-3">
                            {localize('com_app_chat_sidebar_empty')}
                        </p>
                    </div>
                )) : (
                    <>
                        <SidebarSectionLabel>{localize('com_workbench_sidebar.conversations')}</SidebarSectionLabel>
                        {conversations.map((conv) => {
                            const isActive = conv.id === activeConversationId;
                            return (
                                <AppSidebarConvoItem
                                    key={conv.id}
                                    conv={conv}
                                    isActive={isActive}
                                    compact
                                    onClick={() => {
                                        switchConversation(conv);
                                        onOpenConversation?.();
                                        if (isTabletOrMobile) {
                                            setSidebarVisible(false);
                                        }
                                    }}
                                    onRenameSuccess={refreshRenamedConversation}
                                    onDeleteSuccess={async () => {
                                        const list = await fetchConversations().catch(() => null);
                                        if (!list || !isActive) return;
                                        if (list.length > 0) {
                                            switchConversation(list[0]);
                                        } else if (flowId && flowType) {
                                            // Land on the empty state after deleting the last conversation.
                                            navigate(`/app/${flowId}/${flowType}`, {
                                                state: { ...(location.state as object | null), fromDelete: true },
                                            });
                                        }
                                    }}
                                />
                            );
                        })}
                    </>
                )}
            </div>

            {/* Footer user panel: mobile only (<768px) */}
            {compactHeader && (
                <div className="shrink-0 border-t border-border-base px-2 pb-2 pt-1 hidden max-[768px]:block">
                    <UserPopMenu variant="drawer" />
                </div>
            )}
        </div>
    );
}
