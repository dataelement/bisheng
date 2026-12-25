import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { useEffect, useRef, useState } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { useRecoilState, useRecoilValue } from "recoil";
import { ChevronLeft } from "lucide-react";
import { useUnactivate } from "react-activation";
import type { ContextType } from "~/common";
import { Banner } from "~/components/Banners";
import { MobileNav } from "~/components/Nav";
import { MobileAppHistoryDropdown } from "~/components/Nav/MobileAppHistoryDropdown";
import NavToggle from "~/components/Nav/NavToggle";
import { useAuthContext, useLocalize } from "~/hooks";
import { SideNav } from "~/pages/appChat/SideNav";
import {
  copyAppChatReturnTo,
  copyAppChatOrigin,
  normalizeAppChatReturn,
  resolveAppChatExitNavigateTarget,
  writeAppChatReturnTo,
} from "~/pages/appChat/appChatOrigin";
import {
  appConversationsState,
  sidebarVisibleState,
} from "~/pages/appChat/store/appSidebarAtoms";
import store from "~/store";
import { cn, generateUUID } from "~/utils";

export default function AppRoot() {
  const location = useLocation();
  const localize = useLocalize();
  const [bannerHeight, setBannerHeight] = useState(0);
  const [navVisible, setNavVisible] = useState(() => {
    const savedNavVisible = localStorage.getItem("navVisible");
    return savedNavVisible !== null ? JSON.parse(savedNavVisible) : true;
  });
  const [isHovering, setIsHovering] = useState(false);
  // The temporary history panel shares no state with the docked sidebar preference.
  const [appHistoryOpen, setAppHistoryOpen] = useState(false);

  const navigate = useNavigate();
  const { isAuthenticated } = useAuthContext();
  const [, setAppConversations] = useRecoilState(appConversationsState);
  const [sidebarVisible, setSidebarVisible] =
    useRecoilState(sidebarVisibleState);
  const mobileNavHidden = useRecoilValue(store.chatMobileNavHiddenState);
  const {
    channel,
    capabilities,
    layout: { isNarrowViewport, isCompactViewport },
  } = useClientEnvironment();
  const hasHostChatHeader = capabilities?.hasHostChatHeader ?? false;

  const isDesktopEmbed = channel === "desktop";
  // Narrow desktop panes overlay the same app sidebar so the conversation can use the full width.
  const overlaysDesktopSidebar = isDesktopEmbed && isNarrowViewport;
  const appSidebarVisible = overlaysDesktopSidebar ? appHistoryOpen : sidebarVisible;
  const sidebarWidth = 240;
  const isAppConversationRoute = /^\/app\/[^/]+\/[^/]+\/[^/]+(?:\/|$)/.test(
    location.pathname,
  );

  const isCompactAppSurface =
    !isDesktopEmbed && isCompactViewport && location.pathname.includes("/app/");
  const showCompactAppHeader = isCompactAppSurface && !hasHostChatHeader;
  const showFloatingBack = !hasHostChatHeader && !appSidebarVisible && !isCompactAppSurface;
  const scrollLockPrevRef = useRef<{ body: string; html: string } | null>(null);

  type AppSurfaceLocationState = { appSurfaceReturn?: string };

  const toggleSidebar = () => {
    const setVisible = overlaysDesktopSidebar ? setAppHistoryOpen : setSidebarVisible;
    setVisible((visible) => !visible);
  };
  const closeAppHistory = () => setAppHistoryOpen(false);
  const handleGoBack = () => {
    const pathSegments = location.pathname.split("/").filter(Boolean);
    const appSegmentIndex = pathSegments.indexOf("app");
    const conversationId =
      appSegmentIndex >= 0 ? pathSegments[appSegmentIndex + 1] : "";
    const target = resolveAppChatExitNavigateTarget(
      conversationId || undefined,
      { state: location.state, search: location.search },
    );
    navigate(target, { replace: target === "/apps" });
  };
  const handleCreateNewAppChat = () => {
    const pathSegments = location.pathname.split("/").filter(Boolean);
    const appSegmentIndex = pathSegments.indexOf("app");
    const flowId =
      appSegmentIndex >= 0 ? pathSegments[appSegmentIndex + 2] : "";
    const flowType =
      appSegmentIndex >= 0 ? pathSegments[appSegmentIndex + 3] : "";
    const conversationId =
      appSegmentIndex >= 0 ? pathSegments[appSegmentIndex + 1] : "";
    if (!flowId || !flowType) {
      navigate("/apps");
      return;
    }
    const chatId = generateUUID(32);
    if (conversationId) copyAppChatOrigin(conversationId, chatId);
    if (conversationId) copyAppChatReturnTo(conversationId, chatId);
    const now = new Date().toISOString();
    setAppConversations((prev) => [
      {
        id: chatId,
        title: localize("com_ui_new_chat"),
        flowId,
        flowType: Number(flowType),
        updatedAt: now,
        createdAt: now,
      },
      ...prev,
    ]);
    navigate(`/app/${chatId}/${flowId}/${flowType}`, { state: location.state });
  };

  // Back-fill sessionStorage from URL/state so back button only relies on conversation return target.
  useEffect(() => {
    if (!isAppConversationRoute) return;
    const pathSegments = location.pathname.split("/").filter(Boolean);
    const appSegmentIndex = pathSegments.indexOf("app");
    const conversationId =
      appSegmentIndex >= 0 ? pathSegments[appSegmentIndex + 1] : "";
    if (!conversationId) return;
    const normalizedReturnTo =
      normalizeAppChatReturn(
        new URLSearchParams(location.search).get("returnTo"),
      ) ??
      normalizeAppChatReturn(
        (location.state as AppSurfaceLocationState | null)?.appSurfaceReturn,
      );
    if (normalizedReturnTo)
      writeAppChatReturnTo(conversationId, normalizedReturnTo);
  }, [
    isAppConversationRoute,
    location.pathname,
    location.search,
    location.state,
  ]);

  useEffect(() => {
    if (!isAuthenticated) {
      return;
    }
    const prevBodyOverflow = document.body.style.overflow;
    const prevHtmlOverflow = document.documentElement.style.overflow;
    scrollLockPrevRef.current = {
      body: prevBodyOverflow,
      html: prevHtmlOverflow,
    };
    document.body.style.overflow = "hidden";
    document.documentElement.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevBodyOverflow;
      document.documentElement.style.overflow = prevHtmlOverflow;
      scrollLockPrevRef.current = null;
    };
  }, [isAuthenticated]);

  // KeepAlive deactivation does not unmount this component; ensure global
  // scroll lock is released when leaving the app-chat surface.
  useUnactivate(() => {
    const prev = scrollLockPrevRef.current;
    if (!prev) return;
    document.body.style.overflow = prev.body;
    document.documentElement.style.overflow = prev.html;
    scrollLockPrevRef.current = null;
  });

  useEffect(() => {
    if (!showCompactAppHeader && !overlaysDesktopSidebar) setAppHistoryOpen(false);
  }, [showCompactAppHeader, overlaysDesktopSidebar]);

  if (!isAuthenticated) {
    return null;
  }
  // Root uses h-full so it fills the MainLayout panel whatever that panel's
  // height is; inner height math is relative (100%) too.
  return (
    <div className="h-full w-full overflow-hidden">
      {/* Page header banner */}
      <Banner onHeightChange={setBannerHeight} />
      <div
        className={cn(
          "flex w-full overflow-hidden bg-white",
          isAppConversationRoute
            ? " touch-mobile:p-0 max-[768px]:p-0"
            : " touch-mobile:p-0",
        )}
        style={{ height: `calc(100% - ${bannerHeight}px)` }}
      >
        <div
          className={cn(
            "relative z-0 flex h-full w-full overflow-hidden",
            "bg-white p-0",
          )}
          onKeyDown={(event) => {
            if (
              overlaysDesktopSidebar && appHistoryOpen &&
              event.key === "Escape" && !event.defaultPrevented
            ) {
              event.preventDefault();
              closeAppHistory();
              event.currentTarget.querySelector<HTMLElement>("#toggle-left-nav")?.focus();
            }
          }}
        >
          {/* Keep the toggle before the sidebar in the keyboard tab order. */}
          {(isDesktopEmbed || !isNarrowViewport) && !isCompactAppSurface && (
            <NavToggle
              navVisible={appSidebarVisible}
              onToggle={toggleSidebar}
              isHovering={isHovering}
              setIsHovering={setIsHovering}
              className={cn(
                "absolute top-1/2 z-[50]",
                overlaysDesktopSidebar && appSidebarVisible
                  ? "left-[min(235px,calc(100%-32px))]"
                  : "left-0",
              )}
              translateX={overlaysDesktopSidebar ? undefined : sidebarWidth - 5}
            />
          )}

          {(!isNarrowViewport || (overlaysDesktopSidebar && appHistoryOpen)) && (
            <div
              id="chat-history-nav"
              className={cn(
                "transition-all duration-300 overflow-hidden flex-shrink-0",
                overlaysDesktopSidebar && "absolute inset-y-0 left-0 z-[45] max-w-[calc(100%-32px)] shadow-md",
                appSidebarVisible ? "w-[240px]" : "w-0",
              )}
            >
              <SideNav
                compactHeader={!isDesktopEmbed && isCompactViewport}
                onOpenConversation={overlaysDesktopSidebar ? closeAppHistory : undefined}
              />
            </div>
          )}

          {/* Keep the return action available while the app sidebar is hidden. */}
          {showFloatingBack && (
            <div className="absolute left-3 top-[9px] z-[40] flex items-center gap-2">
              <button
                type="button"
                onClick={handleGoBack}
                className="flex size-8 shrink-0 items-center justify-center rounded-lg text-text-1 transition-colors hover:bg-fill-1"
                aria-label={localize("com_ui_go_back")}
              >
                <ChevronLeft size={16} className="text-text-1" />
              </button>
              <span aria-hidden="true" className="h-4 w-px shrink-0 bg-fill-3" />
            </div>
          )}

          {/* Chat panel (routed) */}
          <div className={cn(
            "relative flex h-full max-w-full min-w-0 flex-1 flex-col overflow-hidden",
            // The title shares its row with the back button above.
            (showFloatingBack || (isDesktopEmbed && (overlaysDesktopSidebar || !appSidebarVisible))) && "[&_.dsh-chat-header]:!pl-16",
          )}>
            {showCompactAppHeader && !mobileNavHidden && (
              <div className="shrink-0 overflow-hidden rounded-t-xl bg-white">
                <MobileNav
                  variant="chat"
                  navVisible={sidebarVisible}
                  setNavVisible={setSidebarVisible}
                  persistNavVisibleInLocalStorage={false}
                  navigateToNewChatPath={false}
                  onNewChat={handleCreateNewAppChat}
                  onMenuClick={isNarrowViewport ? undefined : toggleSidebar}
                  appSurfaceBackAction={handleGoBack}
                  appHistoryDropdownOpen={appHistoryOpen}
                  onToggleAppHistoryDropdown={() =>
                    setAppHistoryOpen((o) => !o)
                  }
                />
              </div>
            )}
            {showCompactAppHeader && (
              <MobileAppHistoryDropdown
                open={appHistoryOpen}
                onClose={closeAppHistory}
              />
            )}
            <div className="min-h-0 min-w-0 flex-1 overflow-hidden bg-white">
              <Outlet
                context={{ navVisible, setNavVisible } satisfies ContextType}
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
