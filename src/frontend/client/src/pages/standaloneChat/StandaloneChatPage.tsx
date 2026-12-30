import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { useRecoilState } from 'recoil';
import { hostSessionManaged } from '@bisheng/api-client';
import { platformAuth } from '~/api/request';
import { useAuthContext, useMediaQuery, usePrefersMobileLayout } from '~/hooks';
import { getBysConfigApi } from '~/api/apps';
import { AuthContext } from '~/hooks/AuthContext';
import { MobileNav } from '~/components/Nav';
import NavToggle from '~/components/Nav/NavToggle';
import { sidebarVisibleState } from '~/pages/appChat/store/appSidebarAtoms';
import AppChat from '~/pages/appChat';
import { ChatEmptyState } from '~/pages/appChat/components/ChatEmptyState';
import { cn } from '~/utils';
import { resolveStandaloneApiVersion, StandaloneChatContext } from './StandaloneChatContext';
import type { StandaloneChatContextValue } from './StandaloneChatContext';
import { StandaloneSideNav } from './StandaloneSideNav';
import { useStandaloneSidebar } from './hooks/useStandaloneSidebar';
import { loadStandaloneAutoRerunOnOpen } from './standaloneAutoRerunConfig';
import { GuestAppUnavailable } from './components/GuestAppUnavailable';

interface StandaloneChatPageProps {
  mode: 'guest' | 'auth';
  flowType: 'workflow' | 'assistant';
}

const FLOW_TYPE_MAP = {
  workflow: '10',
  assistant: '5',
};

// Minimal auth context for guest mode — provides "not authenticated" values
// without making any API calls or triggering 401 redirects.
const noop = () => { };
const guestAuthValue = {
  user: undefined,
  token: undefined,
  isAuthenticated: false,
  isUserLoading: false,
  error: undefined,
  login: noop as any,
  logout: noop,
  setError: noop as any,
  roles: {},
};

export default function StandaloneChatPage({ mode, flowType }: StandaloneChatPageProps) {
  // Guest mode: wrap in a lightweight AuthContext that provides "not authenticated"
  // values so child components (ChatView, MessageUser) that call useAuthContext()
  // don't throw. This avoids using AuthContextProvider which makes API calls and
  // triggers 401 redirects in production.
  if (mode === 'guest') {
    return (
      <AuthContext.Provider value={guestAuthValue}>
        <StandaloneChatInner mode={mode} flowType={flowType} />
      </AuthContext.Provider>
    );
  }

  // Auth mode: AuthContextProvider is already provided by the parent AuthLayout
  return <AuthStandaloneChatInner mode={mode} flowType={flowType} />;
}

// Auth mode wrapper: redirect to login when user is not authenticated
function AuthStandaloneChatInner({ mode, flowType }: StandaloneChatPageProps) {
  const { user, isUserLoading, logout } = useAuthContext();

  useEffect(() => {
    if (!isUserLoading && !user) {
      if (hostSessionManaged(platformAuth)) return;
      logout();
    }
  }, [isUserLoading, user, logout]);

  if (!user) return null;

  return <StandaloneChatInner mode={mode} flowType={flowType} />;
}

function StandaloneChatInner({ mode, flowType }: StandaloneChatPageProps) {
  const { flowId } = useParams<{ flowId: string }>();
  const [sidebarVisible, setSidebarVisible] = useRecoilState(sidebarVisibleState);
  const [isHovering, setIsHovering] = useState(false);
  const [configReady, setConfigReady] = useState(flowType !== 'workflow');
  const [autoRerunOnOpen, setAutoRerunOnOpen] = useState(false);
  const isTabletOrMobile = usePrefersMobileLayout();
  const isChatShellCompact = useMediaQuery('(max-width: 1023px)');
  const sidebarWidth = 240;

  const apiVersion = resolveStandaloneApiVersion(mode);
  const numericFlowType = FLOW_TYPE_MAP[flowType];
  const isGuestMode = mode === 'guest';

  useEffect(() => {
    if (flowType !== 'workflow') {
      setAutoRerunOnOpen(false);
      setConfigReady(true);
      return;
    }

    let active = true;
    setConfigReady(false);
    loadStandaloneAutoRerunOnOpen(flowType, getBysConfigApi)
      .then((enabled) => {
        if (!active) return;
        setAutoRerunOnOpen(enabled);
      })
      .finally(() => {
        if (active) setConfigReady(true);
      });

    return () => {
      active = false;
    };
  }, [flowType]);

  const contextValue: StandaloneChatContextValue = {
    mode,
    flowType,
    flowId: flowId ?? '',
    apiVersion,
    autoRerunOnOpen: flowType === 'workflow' && autoRerunOnOpen,
  };

  // Lifted to page level so both sidebar and chat panel share one instance
  // (single init, single draft registry, shared createNewChat for CTA).
  const sidebar = useStandaloneSidebar(contextValue);
  const { activeChatId, historyLoaded, createNewChat, accessState } = sidebar;

  const toggleSidebar = () => setSidebarVisible((prev) => !prev);

  if (!flowId) return null;

  // Guest: neutral gray page + one white rounded shell (ref. design: gray backdrop, white card)
  const guestOuterShell = isGuestMode
    ? 'flex min-h-0 min-w-0 flex-1 flex-row overflow-hidden rounded-2xl bg-white shadow-[0_4px_32px_rgba(0,0,0,0.08)]'
    : 'contents';

  // A share link that no longer resolves gets the shell and nothing else.
  // Keeping AppChat unmounted is the point: it would otherwise open a socket
  // that can only fail, and a locally remembered conversation would race the
  // detail request and mount the chat before the denial arrives.
  if (isGuestMode && accessState !== 'ok' && accessState !== 'loading') {
    return (
      <div className="flex bg-[#DCDDDF]" style={{ height: '100dvh' }}>
        <div className="relative z-0 flex h-full w-full overflow-hidden bg-[#DCDDDF] p-2">
          <div className={guestOuterShell}>
            <GuestAppUnavailable state={accessState} />
          </div>
        </div>
      </div>
    );
  }

  return (
    <StandaloneChatContext.Provider value={contextValue}>
      <div
        className={cn('flex', isGuestMode ? 'bg-[#DCDDDF]' : 'bg-[#F9F9F9]')}
        style={{ height: '100dvh' }}
      >
        <div
          className={cn(
            'relative z-0 flex h-full w-full overflow-hidden p-2',
            isGuestMode ? 'bg-[#DCDDDF]' : 'bg-[#F4F5F7]',
          )}
        >
          {/* Mobile overlay sidebar (covers full area; stays outside the guest rounded shell) */}
          {isTabletOrMobile && sidebarVisible && (
            <div className="absolute inset-0 z-[70] flex">
              <div className="h-full w-[240px] max-w-[240px] bg-white shadow-[4px_0_24px_rgba(0,0,0,0.06)] pt-[env(safe-area-inset-top,0px)]">
                <StandaloneSideNav sidebar={sidebar} onCloseSidebar={toggleSidebar} />
              </div>
              <button
                type="button"
                className="flex-1 bg-[rgba(86,88,105,0.55)]"
                aria-label="Close sidebar overlay"
                onClick={toggleSidebar}
              />
            </div>
          )}

          <div className={guestOuterShell}>
            {/* Desktop sidebar */}
            {!isTabletOrMobile && (
              <div
                className={cn(
                  'transition-all duration-300 overflow-hidden flex-shrink-0',
                  sidebarVisible ? 'w-[240px]' : 'w-0',
                )}
              >
                <StandaloneSideNav sidebar={sidebar} />
              </div>
            )}

            {/* Toggle button (desktop) */}
            {!isTabletOrMobile && !isChatShellCompact && (
              <NavToggle
                navVisible={sidebarVisible}
                onToggle={toggleSidebar}
                isHovering={isHovering}
                setIsHovering={setIsHovering}
                className="absolute left-2 top-1/2 z-[50]"
                translateX={sidebarWidth - 5}
              />
            )}

            {/* Chat panel */}
            <div
              className={cn(
                'relative flex h-full max-w-full min-w-0 flex-1 flex-col overflow-hidden',
                'p-0',
              )}
            >
              {isChatShellCompact && (
                <div className="shrink-0 overflow-hidden rounded-t-xl bg-white">
                  <MobileNav
                    variant="chat"
                    navVisible={sidebarVisible}
                    setNavVisible={setSidebarVisible}
                    persistNavVisibleInLocalStorage={false}
                    navigateToNewChatPath={false}
                    onNewChat={createNewChat}
                  />
                </div>
              )}
              <div
                className={cn(
                  'min-h-0 min-w-0 flex-1 overflow-hidden',
                  isGuestMode
                    ? 'bg-white'
                    : 'rounded-xl border border-border-base bg-white shadow-xl',
                  !isGuestMode && 'touch-mobile:rounded-none touch-mobile:border-0 touch-mobile:shadow-none',
                )}
              >
                {activeChatId && configReady ? (
                  <AppChat
                    chatId={activeChatId}
                    flowId={flowId}
                    flowType={numericFlowType}
                    apiVersion={apiVersion}
                    isGuestMode={isGuestMode}
                  />
                ) : historyLoaded ? (
                  <ChatEmptyState onNewChat={createNewChat} />
                ) : null}
              </div>
            </div>
          </div>
        </div>
      </div>
    </StandaloneChatContext.Provider>
  );
}
