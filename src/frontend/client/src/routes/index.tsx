import { NavigationProvider } from '~/layouts/navigation/NavigationProvider';
import { HostedWorkspace } from '~/layouts/navigation/HostedWorkspace';
import { useNavigationState } from '~/layouts/navigation/context';
import { ClientEnvironmentSync } from "./ClientEnvironmentSync";
import { ApiErrorWatcher, Login, TwoFactorScreen } from "@/components/Auth";
import { AuthContextProvider } from "@/hooks/AuthContext";
import { lazy, Suspense, type ReactNode } from "react";
import {
  createBrowserRouter,
  Navigate,
  Outlet,
  useParams,
  useMatch,
} from "react-router-dom";
import ChatRoute from "./ChatRoute";
import LoginLayout from "./Layouts/Login";
import { useClientEnvironment } from "~/hooks/useClientEnvironment";
import { RequireLogin } from "./RequireLogin";
import RouteErrorBoundary from "./RouteErrorBoundary";
// import ShareRoute from './ShareRoute';
import MainLayout from "@/layouts/MainLayout";
import Page404 from "@/pages/Page404";
import Page403 from "@/pages/Page403";
import { AliveScope } from "react-activation";
import AppRoot from "./AppRoot";
import Root from "./Root";
import MenuUnavailablePage from "@/pages/MenuUnavailablePage";
import { useAuthContext, useLocalize } from "@/hooks";
import MenuApprovalPluginGate from "@/layouts/MenuApprovalPluginGate";
import { appsSectionLinkTarget } from "@/layouts/appModuleNavPaths";
import { canOpenWorkbench } from "@/utils/platformAccess";
import { LoadingIcon } from "~/components/ui/icon/Loading";

import { usePrefersMobileLayout } from "~/hooks";
import { squareTypePath } from "~/pages/square/squarePaths";

// Route-level code splitting (ledger #27): only the primary landing path
// (login + main layout + chat home) ships in the entry chunk; every other
// page loads on first navigation.
const WebView = lazy(() => import("@/components/WebView"));
const AppChat = lazy(() => import("@/pages/appChat"));
const AppChatEntry = lazy(() => import("@/pages/appChat/AppChatEntry"));
const AppCenter = lazy(() => import("@/pages/apps").then(module => ({ default: module.AppCenter })));
const BishengApps = lazy(() => import("@/pages/apps/BishengApps").then(module => ({ default: module.BishengApps })));
const ExternalAppEntry = lazy(() => import("@/pages/apps/ExternalAppEntry"));
const ExplorePlaza = lazy(() => import("@/pages/apps/explore").then((module) => ({ default: module.ExplorePlaza })));
const Share = lazy(() => import("@/pages/share"));
const SkillCenterPage = lazy(() =>
  import("~/pages/skills/SkillCenterPage").then((module) => ({
    default: module.SkillCenterPage,
  })),
);
const Sop = lazy(() => import("@/components/Sop"));
const Subscription = lazy(() => import("~/pages/Subscription"));
const Knowledge = lazy(() => import("~/pages/knowledge"));
const ChannelSettingsPage = lazy(() =>
  import("~/pages/Subscription/ChannelSettings/ChannelSettingsPage").then(
    (module) => ({
      default: module.ChannelSettingsPage,
    }),
  ),
);
const KnowledgeSpaceSettingsPage = lazy(() =>
  import("~/pages/knowledge/SpaceSettings/KnowledgeSpaceSettingsPage").then(
    (module) => ({
      default: module.KnowledgeSpaceSettingsPage,
    }),
  ),
);
const WorkCitationPreview = lazy(() =>
  import("~/pages/knowledge/WorkCitationPreview").then((module) => ({
    default: module.WorkCitationPreview,
  })),
);
const FilePreviewPage = lazy(
  () => import("~/pages/knowledge/FilePreview/FilePreviewPage"),
);
const ArticlePage = lazy(
  () => import("~/pages/Subscription/Article/ArticlePage"),
);
const DevLogin = lazy(() => import("~/pages/DevLogin"));
const StandaloneChatPage = lazy(
  () => import("~/pages/standaloneChat/StandaloneChatPage"),
);
const MediaPlaybackPage = lazy(() => import("~/pages/media/MediaPlaybackPage"));
const SettingsPage = lazy(() => import("~/pages/settings/SettingsPage"));
const SquarePage = lazy(() =>
  import("~/pages/square/SquarePage").then((module) => ({
    default: module.SquarePage,
  })),
);
const LibraryPage = lazy(() =>
  import("~/pages/Library/LibraryPage").then((module) => ({
    default: module.LibraryPage,
  })),
);
const CapabilityCenterPage = lazy(() =>
  import("~/pages/capabilities/CapabilityCenterPage").then((module) => ({
    default: module.CapabilityCenterPage,
  })),
);

function RouteLoading() {
  return (
    <div className="flex h-full min-h-[50vh] w-full items-center justify-center">
      <LoadingIcon className="size-16 text-blue-500" />
    </div>
  );
}

const suspended = (node: ReactNode) => (
  <Suspense fallback={<RouteLoading />}>{node}</Suspense>
);

function NavigationLanding() {
  const t = useLocalize();
  return <div className="m-auto text-body text-text-2">{t('com_workbench_sidebar.select')}</div>;
}

function HomeEntryRedirect() {
  const { user } = useAuthContext();
  const layout = useNavigationState()?.layout;
  const plugins = layout?.web_menu ?? (user as { plugins?: string[] } | null)?.plugins;
  if (!Array.isArray(plugins)) {
    return <Navigate to="/c/new" replace />;
  }
  const canOpenWorkbenchEntry = canOpenWorkbench({
    role: user?.role,
    plugins,
    is_department_admin: (user as { is_department_admin?: boolean } | null)
      ?.is_department_admin,
  });
  if (!canOpenWorkbenchEntry) {
    return <Navigate to="/404" replace />;
  }
  const has = (id: string) => plugins.includes(id);
  // Only users with WEB_MENU `home` land on chat home; do not use menu_approval_mode here — it incorrectly
  // forced /c/new for every user when approval was on (same class of bug as apps center).
  if (has("home")) {
    return <Navigate to="/c/new" replace />;
  }
  if (layout) {
    const first = layout.entries.find(item => item.kind === 'builtin' && item.access === 'granted');
    const routes = new Map([
      ['knowledge_space', '/knowledge'], ['apps', '/apps'], ['subscription', '/channel'],
      ['capabilities', '/capabilities'], ['square', '/square'],
    ]);
    if (first) return <Navigate to={routes.get(first.id) ?? '/navigation'} replace />;
    if (layout.entries.some(entry => entry.kind !== "builtin")) return <Navigate to="/navigation" replace />;
    return <Navigate to={layout.menu_approval_mode_workbench ? '/menu-unavailable?plugin=home' : '/menu-unavailable'} replace />;
  }
  if (has("apps")) {
    return <Navigate to={appsSectionLinkTarget()} replace />;
  }
  if (has("subscription")) {
    return <Navigate to="/channel" replace />;
  }
  if (has("knowledge_space")) {
    return <Navigate to="/knowledge" replace />;
  }
  // In approval mode, a new user may have workbench entry but no nav plugins yet.
  // Send them to the default apply page so they can request access instead of seeing
  // a dead-end generic message.
  // Workspace landing fallback uses the workbench approval scope (legacy flag as fallback).
  const menuApprovalMode = Boolean(
    (
      user as {
        menu_approval_mode_workbench?: boolean;
        menu_approval_mode?: boolean;
      } | null
    )?.menu_approval_mode_workbench ??
    (user as { menu_approval_mode?: boolean } | null)?.menu_approval_mode,
  );
  if (menuApprovalMode) {
    return <Navigate to="/menu-unavailable?plugin=home" replace />;
  }
  return <Navigate to="/menu-unavailable" replace />;
}

function AppsExploreRoute() {
  const isMobile = usePrefersMobileLayout();
  return isMobile ? (
    <ExplorePlaza />
  ) : (
    <Navigate to={squareTypePath("apps")} replace />
  );
}

// Guard deep links before MainLayout can discard the anonymous return location.
// Keep the same component tree when switching between hosted and other routes.
function WorkbenchLayout() {
  const hosted = useMatch("/navigation/hosted/:id");
  const { channel } = useClientEnvironment();
  return (
    <RequireLogin enabled={Boolean(hosted) && channel === "web"}>
      <NavigationProvider><AliveScope><MainLayout /></AliveScope></NavigationProvider>
    </RequireLogin>
  );
}

const AuthLayout = () => (
  <AuthContextProvider>
    <Outlet />
    <ApiErrorWatcher />
  </AuthContextProvider>
);

export const LegacyRedirect = ({
  toPattern,
}: {
  toPattern: (params: Record<string, string | undefined>) => string;
}) => {
  const params = useParams();
  return <Navigate to={toPattern(params)} replace />;
};

const baseConfig = {
  //@ts-ignore
  basename: __APP_ENV__.BASE_URL,
};

export const router = createBrowserRouter(
  [
    {
      element: (
        <>
          <ClientEnvironmentSync />
          <Outlet />
        </>
      ),
      children: [
        {
          element: <AuthLayout />,
          errorElement: <RouteErrorBoundary />,
          children: [
            {
              path: __APP_ENV__.BISHENG_HOST,
              element: <LoginLayout />,
              children: [
                { path: "login", element: <Login /> },
                { path: "login/2fa", element: <TwoFactorScreen /> },
              ],
            },
            {
              path: "/",
              element: <WorkbenchLayout />,
              children: [
                {
                  path: "",
                  element: <Root />,
                  children: [
                    { index: true, element: <HomeEntryRedirect /> },
                    {
                      path: "c/skills",
                      element: (
                        <MenuApprovalPluginGate pluginId="capabilities">
                          {suspended(<SkillCenterPage />)}
                        </MenuApprovalPluginGate>
                      ),
                    },
                    {
                      path: "c/media-playback",
                      element: (
                        <MenuApprovalPluginGate pluginId="home">
                          {suspended(<MediaPlaybackPage />)}
                        </MenuApprovalPluginGate>
                      ),
                    },
                    {
                      path: "c/:conversationId?",
                      element: (
                        <MenuApprovalPluginGate pluginId="home">
                          <ChatRoute />
                        </MenuApprovalPluginGate>
                      ),
                    },
                    {
                      path: "linsight/:conversationId?",
                      element: suspended(
                        // F035: task mode has its own menu permission key, split from `home`
                        <MenuApprovalPluginGate pluginId="linsight_task_mode">
                          <Sop />
                        </MenuApprovalPluginGate>,
                      ),
                    },
                    {
                      path: "linsight/case/:sopId",
                      element: suspended(
                        <MenuApprovalPluginGate pluginId="linsight_task_mode">
                          <Sop />
                        </MenuApprovalPluginGate>,
                      ),
                    },
                  ],
                },
                {
                  path: "app",
                  element: <AppRoot />,
                  children: [
                    {
                      path: ":fid/:type",
                      element: suspended(<AppChatEntry />),
                    },
                    {
                      path: ":conversationId/:fid/:type",
                      element: suspended(<AppChat />),
                    },
                  ],
                },
                {
                  path: "chat/:conversationId/:fid/:type",
                  element: (
                    <LegacyRedirect
                      toPattern={(p) =>
                        `/app/${p.conversationId}/${p.fid}/${p.type}`
                      }
                    />
                  ),
                },
                {
                  path: "apps",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="apps">
                      <AppCenter />
                    </MenuApprovalPluginGate>,
                  ),
                  children: [
                    { index: true, element: suspended(<BishengApps />) },
                  ],
                },
                {
                  // v3.1.0-alpha1 F001: the standalone cloud-workbench page is gone; hosted apps live in
                  // the app center and square. Keep the address so bookmarks land on the app center.
                  path: "apps/cloud-workbenches",
                  element: <Navigate to="/apps" replace />,
                },
                {
                  path: "external-apps/:id/open",
                  element: suspended(<ExternalAppEntry />),
                },
                {
                  path: "apps/explore",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="apps">
                      <AppsExploreRoute />
                    </MenuApprovalPluginGate>,
                  ),
                },

                { path: "library", element: suspended(<LibraryPage />) },
                { path: "navigation/hosted/:id", element: <HostedWorkspace /> },
                { path: "navigation", element: <NavigationLanding /> },
                { path: "square", element: suspended(<MenuApprovalPluginGate pluginId="square"><SquarePage /></MenuApprovalPluginGate>) },
                {
                  path: "capabilities",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="capabilities">
                      <CapabilityCenterPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "skills",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="capabilities">
                      <SkillCenterPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "channel",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="subscription">
                      <Subscription />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "channel/create",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="subscription">
                      <ChannelSettingsPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "channel/:channelId/settings",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="subscription">
                      <ChannelSettingsPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "channel/share/:channelId",
                  element: suspended(<Subscription />),
                },
                {
                  path: "channel/:channelId",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="subscription">
                      <Subscription />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="knowledge_space">
                      <Knowledge />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge/create",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="knowledge_space">
                      <KnowledgeSpaceSettingsPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge/space/:spaceId/settings",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="knowledge_space">
                      <KnowledgeSpaceSettingsPage />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge/space/:spaceId",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="knowledge_space">
                      <Knowledge />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge/space/:spaceId/folder/:folderId",
                  element: suspended(
                    <MenuApprovalPluginGate pluginId="knowledge_space">
                      <Knowledge />
                    </MenuApprovalPluginGate>,
                  ),
                },
                {
                  path: "knowledge/share/:spaceId",
                  element: suspended(<Knowledge />),
                },

                {
                  path: "settings/:section?",
                  element: suspended(<SettingsPage />),
                },
                { path: "menu-unavailable", element: <MenuUnavailablePage /> },
              ],
            },
            // Standalone chat — auth (login required, inside AuthLayout)
            {
              path: "chat/flow/auth/:flowId",
              element: suspended(
                <StandaloneChatPage mode="auth" flowType="workflow" />,
              ),
            },
            {
              path: "chat/assistant/auth/:flowId",
              element: suspended(
                <StandaloneChatPage mode="auth" flowType="assistant" />,
              ),
            },

            // Share links are viewable by any LOGGED-IN user (owner or not) — every
            // endpoint behind them is login-gated, so an anonymous visitor must go
            // through login first and is returned here afterwards.
            {
              path: "share/:token/:vid?",
              element: suspended(
                <RequireLogin>
                  <Share />
                </RequireLogin>,
              ),
            },
            {
              path: "knowledge/work-citation",
              element: suspended(<WorkCitationPreview />),
            },
            {
              path: "knowledge/file/:fileId",
              element: suspended(<FilePreviewPage />),
            },
            {
              path: "channel/:channelId/article/:articleId",
              element: suspended(<ArticlePage />),
            },
          ],
        },
        // Standalone chat — guest (no login, outside AuthLayout to avoid 401 redirect)
        {
          path: "chat/flow/:flowId",
          element: suspended(
            <StandaloneChatPage mode="guest" flowType="workflow" />,
          ),
          errorElement: <RouteErrorBoundary />,
        },
        {
          path: "chat/assistant/:flowId",
          element: suspended(
            <StandaloneChatPage mode="guest" flowType="assistant" />,
          ),
          errorElement: <RouteErrorBoundary />,
        },
        { path: "/html", element: suspended(<WebView />) },
        { path: "/__dev/login", element: suspended(<DevLogin />) },
        { path: "/404", element: <Page404 /> },
        { path: "/403", element: <Page403 /> },
        { path: "*", element: <Navigate to="/404" replace /> },
      ],
    },
  ],
  baseConfig,
);
