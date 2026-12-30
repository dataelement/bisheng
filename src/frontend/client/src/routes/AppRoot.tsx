import { useEffect, useRef } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { useRecoilState, useRecoilValue } from "recoil";
import { useUnactivate } from "react-activation";
import type { ContextType } from "~/common";
import { MobileNav } from "~/components/Nav";
import { AppChatLoadingBoundary } from "~/pages/appChat/AppChatLoading";
import { PageLoadingBoundary } from "~/components/ui/icon/Loading/PageLoading";
import { useAuthContext } from "~/hooks";
import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { normalizeAppChatReturn, writeAppChatReturnTo } from "~/pages/appChat/appChatOrigin";
import store from "~/store";

export default function AppRoot() {
  const location = useLocation();
  const { isAuthenticated } = useAuthContext();
  const { channel, layout: { isNarrowViewport } } = useClientEnvironment();
  const [navVisible, setNavVisible] = useRecoilState(store.chatHistoryDrawerOpen);
  const mobileNavHidden = useRecoilValue(store.chatMobileNavHiddenState);
  const isAppConversationRoute = /^\/app\/[^/]+\/[^/]+\/[^/]+(?:\/|$)/.test(
    location.pathname,
  );

  const scrollLockPrevRef = useRef<{ body: string; html: string } | null>(null);

  type AppSurfaceLocationState = { appSurfaceReturn?: string };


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

  if (!isAuthenticated) {
    return null;
  }
  // The app shell owns the viewport height; inner flex containers inherit it.
  return (
    <div className="dsh-chat-root flex h-[100dvh] max-h-[100dvh] min-w-0 flex-col overflow-hidden">
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="relative z-0 flex min-h-0 w-full flex-1 overflow-hidden">
          <div className="relative flex min-h-0 max-w-full flex-1 flex-col overflow-hidden">
            {channel !== "desktop" && isNarrowViewport && !mobileNavHidden ? (
              <div className="shrink-0 overflow-hidden rounded-t-xl bg-white">
                <MobileNav
                  variant="chat"
                  navVisible={navVisible}
                  setNavVisible={setNavVisible}
                  persistNavVisibleInLocalStorage={false}
                />
              </div>
            ) : null}
            <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
              <PageLoadingBoundary>
                <AppChatLoadingBoundary>
                  <Outlet context={{ navVisible, setNavVisible } satisfies ContextType} />
                </AppChatLoadingBoundary>
              </PageLoadingBoundary>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
