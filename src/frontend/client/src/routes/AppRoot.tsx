import { useEffect, useRef } from "react";
import { Outlet, useLocation } from "react-router-dom";
import { useUnactivate } from "react-activation";
import type { ContextType } from "~/common";
import { useAuthContext } from "~/hooks";
import { normalizeAppChatReturn, writeAppChatReturnTo } from "~/pages/appChat/appChatOrigin";
import { cn } from "~/utils";

export default function AppRoot() {
  const location = useLocation();
  const { isAuthenticated } = useAuthContext();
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
  // Root uses h-full so it fills the MainLayout panel whatever that panel's
  // height is; inner height math is relative (100%) too.
  return (
    <div className="h-full w-full overflow-hidden">
      <div
        className={cn(
          "flex h-full w-full overflow-hidden bg-white",
          isAppConversationRoute
            ? " touch-mobile:p-0 max-[768px]:p-0"
            : " touch-mobile:p-0",
        )}
      >
        <div
          className={cn(
            "relative z-0 flex h-full w-full overflow-hidden",
            "bg-white p-0",
          )}
        >
          {/* Chat panel (routed) */}
          <div className={cn(
            "relative flex h-full max-w-full min-w-0 flex-1 flex-col overflow-hidden",
            // The title shares its row with the back button above.
          )}>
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
