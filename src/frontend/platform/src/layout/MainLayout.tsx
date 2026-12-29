import { HeaderTenantScope } from "@/components/HeaderTenantScope";
// @ts-strict-ignore
import { resolveUserAvatarUrl } from '@bisheng/identity';
import { notification, Button, Dropdown, DropdownChevron, DropdownItem, DropdownSeparator, Select, UserAvatar } from '@bisheng/ui';
import { LoadingIcon } from "@/components/bs-icons/loading";

import { GithubIcon } from "@/components/bs-icons";
import { Outlined } from "bisheng-icons";

import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { locationContext } from "@/contexts/locationContext";
import i18next from "i18next";
import { GanttChartIcon, Lock, MoonStar, Sun } from "lucide-react";

import { useDshBrowserConfig } from "@/hooks/useDshBrowserConfig";
import { Tooltip, TooltipProvider } from "@bisheng/ui";
import { Suspense, useContext, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, NavLink, Outlet, matchPath, useLocation, useNavigate } from "react-router-dom";
import { Separator } from "../components/bs-ui/separator";
import { darkContext } from "../contexts/darkContext";
import { userContext } from "../contexts/userContext";
import { platformAuth } from "@/controllers/request";
import { logoutApi } from "../controllers/API/user";
import { User } from "../types/api/user";
import { getBrandAssetUrl } from "../utils/brand";
import { HeaderMenu } from "./HeaderMenu";
import { AdminSetupMenuItems, useAdminSetupBadges } from "./AdminSetupMenuItems";
import { LicenseBanner } from "./LicenseBanner";

const SIDEBAR_LINK_CLASS =
    "navlink mb-[3.5px] flex h-12 w-full items-center justify-center gap-3 rounded-lg px-3 text-sm hover:bg-nav-hover [&>span]:truncate [&>svg]:size-4 [&>svg]:shrink-0";

const INSET_PAGE_PATHS = new Set([
    "/dashboard",
    "/build/client",
    "/build/tools",
    "/build/plugins",
    "/filelib",
    "/dataset",
    "/model/management",
    "/model/finetune",
    "/model/credits",
    "/dsh",
    "/evaluation",
    "/label",
    "/log",
    "/approval",
    "/sys",
    "/tenant",
    "/system-check",
]);

export default function MainLayout() {
    const { dark, setDark } = useContext(darkContext);
    const { appConfig } = useContext(locationContext);

    const { user, setUser } = useContext(userContext);
    const { language, options, changLanguage, t } = useLanguage(user);
    const selectLabels = useSelectLabels();
    const languageOptions = Object.entries(options).map(([value, label]) => ({ value, label }));

    const handleLogout = () => {
        if (platformAuth.native) return platformAuth.native.requestLogout();
        bsConfirm({
            title: `${t("prompt")}!`,
            desc: `${t("menu.logoutContent")}？`,
            okTxt: t("system.confirm"),
            onOk(next) {
                return logoutApi().catch(() => {
                    notification.open({ type: 'warning', description: String(t('platformAuth.localLogoutUnconfirmed')) });
                }).then(() => {
                    const thirdPartyLogoutUrl = localStorage.getItem("THIRD_PARTY_LOGOUT_URL");
                    localStorage.removeItem("isLogin");
                    if (thirdPartyLogoutUrl) {
                        window.location.href = thirdPartyLogoutUrl;
                    } else {
                        setUser(null);
                    }
                    next();
                });
            },
        });
    };

    // 重置密码
    const navigator = useNavigate();
    const JumpResetPage = () => {
        localStorage.setItem("account", user.external_id || user.user_name);
        navigator("/reset");
    };

    // Global super admins and Child Admins bypass business-menu checks.
    // Department admins receive only the system entry by identity.
    const isSuperAdmin = useMemo(() => user.role === "admin", [user]);
    const isGlobalSuper = Boolean(user.is_global_super);
    const adminSetup = useAdminSetupBadges(isGlobalSuper);
    const isDeptAdmin = Boolean(user.is_department_admin);
    const isChildAdmin = Boolean(user.is_child_admin);
    const canManageWorkbenchConfig = isSuperAdmin || isChildAdmin;
    const showSystemNav = isSuperAdmin || isDeptAdmin || isChildAdmin;
    const { config: dshConfig } = useDshBrowserConfig();
    const showDshNav = !!dshConfig?.management_enabled && canManageWorkbenchConfig;
    // 审批管理 — 仅超管 / Child Admin（部门管理员不可见）
    const showApprovalNav = isSuperAdmin || isChildAdmin;
    // Admin-area approval scope (falls back to the legacy global flag for
    // roles saved before the workbench/admin split).
    const menuApprovalMode = Boolean(user.menu_approval_mode_admin ?? user.menu_approval_mode);
    const hasAdminEntry =
        isSuperAdmin ||
        isDeptAdmin ||
        isChildAdmin ||
        Boolean(user.web_menu?.includes("admin") || user.web_menu?.includes("backend"));

    const isMenu = (menu: string) => {
        if (menu === "workstation") {
            return (
                user.web_menu?.includes("workstation") ||
                user.web_menu?.includes("frontend") ||
                canManageWorkbenchConfig
            );
        }
        return user.web_menu?.includes(menu) || isSuperAdmin || isChildAdmin;
    };

    // NavLink matches on pathname only, so every link falling back to
    // /menu-pending?menu=<key> would light up together; disambiguate by `menu`.
    const location = useLocation();
    const hasInsetPanel = INSET_PAGE_PATHS.has(location.pathname.replace(/\/$/, "")) ||
        matchPath("/filelib/:id", location.pathname) !== null ||
        matchPath("/filelib/:id/settings", location.pathname) !== null ||
        matchPath("/log/chatlog/*", location.pathname) !== null;
    const pendingNavClass =
        (menuKey: string) =>
        ({ isActive }: { isActive: boolean }) => {
            const otherPendingMenu =
                location.pathname === "/menu-pending" && new URLSearchParams(location.search).get("menu") !== menuKey;
            return `${SIDEBAR_LINK_CLASS}${isActive && !otherPendingMenu ? " active" : ""}`;
        };

    const u = user as User;
    const hasWorkbenchEntry = u.has_workbench ?? isMenu("workstation");

    // Admin-console menus that can be applied for via the approval system.
    // Mirrors MENU_KEY_VALUES in ApprovalPage (top-level admin menus only).
    const APPROVAL_MENUS = new Set(["board", "build", "plugin_workbench", "knowledge", "model", "evaluation", "mark_task", "log"]);

    /** Show if user has permission OR if the menu supports approval requests */
    const showAdminNav = (menu: string) =>
        isMenu(menu) || (menuApprovalMode && hasAdminEntry && APPROVAL_MENUS.has(menu));

    return (
        <div className="flex">
            <div className="bg-[#f8f8f8] dark:bg-background-main w-full h-screen flex flex-col">
                {isGlobalSuper && <LicenseBanner />}
                {/* 1fr / auto / 1fr keeps the page tabs centered even though the logo and the right cluster differ in width */}
                <div className="grid h-[64px] shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-x-4 bg-[#f8f8f8] dark:bg-background-main relative z-[21]">
                    <div className="flex h-9">
                        <div className="inline-block">
                            {/* @ts-ignore */}
                            <img
                                src={getBrandAssetUrl("headerLogoLight", "/assets/bisheng/login-logo-small.png")}
                                className="w-[104px] ml-[38px] rounded dark:hidden"
                                alt=""
                            />
                            <img
                                src={getBrandAssetUrl("headerLogoDark", "/assets/bisheng/logo-small-dark.png")}
                                className="w-[104px] ml-[38px] rounded hidden dark:block"
                                alt=""
                            />
                        </div>
                    </div>
                    <div>
                        <HeaderMenu />
                    </div>
                    <div className="relative z-10 flex items-center justify-self-end gap-x-4 pr-8">
                        {isGlobalSuper && appConfig.multiTenantEnabled && <HeaderTenantScope user={user} />}
                        <div className="flex items-center gap-x-1">
                            <TooltipProvider>
                                <Tooltip
                                    content={
                                        <>
                                            <p>{t("menu.themeSwitch")}</p>
                                        </>
                                    }
                                >
                                    <Button type="button" size="medium" variant="text" color="default" iconOnly aria-label={t("menu.themeSwitch")} onClick={() => setDark(!dark)}>
                                        <div className="">
                                            {dark ? (
                                                <Sun className="side-bar-button-size dark:text-slate-50 mx-auto w-[13px] h-[13px]" />
                                            ) : (
                                                <MoonStar className="side-bar-button-size mx-auto w-[17px] h-[17px]" />
                                            )}
                                        </div>
                                    </Button>
                                </Tooltip>
                            </TooltipProvider>
                            <Select
                                {...selectLabels}
                                variant="ghost"
                                className="w-auto"
                                aria-label={t("system.language")}
                                options={languageOptions}
                                value={language}
                                onChange={(value) => {
                                    if (value != null) changLanguage(String(value));
                                }}
                            />
                        </div>
                        <Separator className="h-5 border-l border-[#dddddd]" orientation="vertical" />
                        <div className="flex items-center gap-x-2">
                            <UserAvatar
                                className="size-7"
                                fallbackClassName="text-xs"
                                name={u.user_name}
                                src={resolveUserAvatarUrl(u.avatar, __APP_ENV__.BASE_URL)}
                            />
                            <Dropdown
                                trigger="hover"
                                align="end"
                                onOpenChange={(open) => open && adminSetup.refresh()}
                                menu={
                                    <>
                                        {isGlobalSuper && <AdminSetupMenuItems badges={adminSetup.badges} />}
                                        {hasWorkbenchEntry && (
                                            <DropdownItem icon={<GanttChartIcon />} onSelect={() => window.open("/workspace/")}>
                                                {t("menu.workspace")}
                                            </DropdownItem>
                                        )}
                                        <DropdownItem icon={<Lock />} onSelect={JumpResetPage}>
                                            {t("menu.changePwd")}
                                        </DropdownItem>
                                        <DropdownSeparator />
                                        <DropdownItem danger icon={<Outlined.LogOut />} onSelect={handleLogout}>
                                            {t("menu.logout")}
                                        </DropdownItem>
                                    </>
                                }
                            >
                                <Button type="button" variant="text" color="default" className="max-w-40">
                                    <span className="truncate">{user.user_name}</span>
                                    <DropdownChevron />
                                </Button>
                            </Dropdown>
                        </div>
                    </div>
                </div>
                <div className="flex flex-1 min-h-0">
                    <div className="relative z-10 bg-[#f8f8f8] dark:bg-background-main h-full w-[184px] min-w-[184px] px-3  shadow-x1 flex justify-between text-center ">
                        <nav
                            className="w-full overflow-y-auto overflow-x-hidden [&_.navlink>svg]:text-text-2 [&_.navlink.active>svg]:text-inherit"
                            style={{ maxHeight: "calc(100vh - 64px - 90px - var(--license-banner-h, 0px))" }}
                        >
                            {showAdminNav("board") && (
                                <>
                                    <NavLink
                                        to={isMenu("board") ? "/dashboard" : "/menu-pending?menu=board"}
                                        className={pendingNavClass("board")}
                                    >
                                        <Outlined.Dashboard />
                                        <span>{t("menu.dashboard")}</span>
                                    </NavLink>
                                </>
                            )}
                            {(showAdminNav("build") || isMenu("plugin_workbench") || canManageWorkbenchConfig) && (
                                <NavLink
                                    to={
                                        isMenu("build")
                                            ? "/build"
                                            : isMenu("plugin_workbench")
                                              ? "/build/plugins"
                                              : canManageWorkbenchConfig
                                                ? "/build/client"
                                                : "/menu-pending?menu=build"
                                    }
                                    className={pendingNavClass("build")}
                                    data-testid="nav-build"
                                >
                                    <Outlined.Application />
                                    <span>{t("menu.skills")}</span>
                                </NavLink>
                            )}
                            {showAdminNav("knowledge") && (
                                <NavLink
                                    to={isMenu("knowledge") ? "/filelib" : "/menu-pending?menu=knowledge"}
                                    className={pendingNavClass("knowledge")}
                                    data-testid="nav-knowledge"
                                >
                                    <Outlined.Books />
                                    <span>{t("menu.knowledge")}</span>
                                </NavLink>
                            )}
                            {isMenu("dataset") && (
                                <>
                                    <NavLink
                                        to="/dataset"
                                        className={SIDEBAR_LINK_CLASS}
                                    >
                                        <Outlined.File />
                                        <span>{t("menu.dataset")}</span>
                                    </NavLink>
                                </>
                            )}
                            {showAdminNav("model") && (
                                <NavLink
                                    to={isMenu("model") ? "/model" : "/menu-pending?menu=model"}
                                    className={pendingNavClass("model")}
                                    data-testid="nav-model"
                                >
                                    <Outlined.BlocksAndArrows />
                                    <span>{t("menu.models")}</span>
                                </NavLink>
                            )}
                            {showDshNav && (
                                <NavLink to="/dsh" className={SIDEBAR_LINK_CLASS}>
                                    <Outlined.DeviceDesktopExchange aria-hidden="true" />
                                    <span>{t("menu.dshDesktop")}</span>
                                </NavLink>
                            )}
                            {showAdminNav("evaluation") && (
                                <NavLink
                                    to={isMenu("evaluation") ? "/evaluation" : "/menu-pending?menu=evaluation"}
                                    className={pendingNavClass("evaluation")}
                                >
                                    <Outlined.ListSuccess />
                                    <span>{t("menu.evaluation")}</span>
                                </NavLink>
                            )}
                            {showAdminNav("mark_task") && (
                                <NavLink
                                    to={isMenu("mark_task") ? "/label" : "/menu-pending?menu=mark_task"}
                                    className={pendingNavClass("mark_task")}
                                >
                                    <Outlined.Edit />
                                    <span>{t("menu.annotation")}</span>
                                </NavLink>
                            )}
                            {showAdminNav("log") && (
                                <NavLink
                                    to={isMenu("log") ? "/log" : "/menu-pending?menu=log"}
                                    className={pendingNavClass("log")}
                                >
                                    <Outlined.History />
                                    <span>{t("menu.log")}</span>
                                </NavLink>
                            )}
                            {showApprovalNav && (
                                <NavLink
                                    to="/approval"
                                    className={SIDEBAR_LINK_CLASS}
                                    data-testid="nav-approval"
                                >
                                    <Outlined.ApprovalTodo />
                                    <span>{t("menu.approval")}</span>
                                </NavLink>
                            )}
                            {showSystemNav && (
                                <>
                                    <NavLink
                                        to="/sys"
                                        className={SIDEBAR_LINK_CLASS}
                                        data-testid="nav-system"
                                    >
                                        <Outlined.Setting />
                                        <span>{t("menu.system")}</span>
                                    </NavLink>
                                </>
                            )}
                            {isSuperAdmin && appConfig.multiTenantEnabled && (
                                <>
                                    <NavLink
                                        to="/tenant"
                                        className={SIDEBAR_LINK_CLASS}
                                    >
                                        <Outlined.City />
                                        <span>{t("menu.tenant")}</span>
                                    </NavLink>
                                </>
                            )}
                        </nav>
                        {!appConfig.noFace && (
                            <div className="absolute left-0 bottom-0 w-[180px] p-2">
                                <div className="help flex items-between my-2">
                                    <TooltipProvider>
                                        <Tooltip
                                            content={
                                                <>
                                                    <p>{t("menu.github")}</p>
                                                </>
                                            }
                                        >
                                            <span
                                                tabIndex={0}
                                                className="h-[72px] w-[78px] cursor-pointer bg-background-tip rounded-lg hover:bg-[#1b1f23] hover:text-[white] transition-all dark:hover:bg-background-tip-darkhover"
                                            >
                                                <Link className="flex h-full w-full flex-col items-center justify-center" to={"https://github.com/dataelement/bisheng"} target="_blank">
                                                    <GithubIcon className="side-bar-button-size mx-auto w-5 h-5 " />
                                                    <span className="block text-[12px] mt-[8px] font-bold">
                                                        {t("menu.github")}
                                                    </span>
                                                </Link>
                                            </span>
                                        </Tooltip>
                                    </TooltipProvider>
                                    <Separator className="mx-1" orientation="vertical" />
                                    <TooltipProvider>
                                        <Tooltip
                                            content={
                                                <>
                                                    <p>{t("menu.document")}</p>
                                                </>
                                            }
                                        >
                                            <span
                                                tabIndex={0}
                                                className="h-[72px] w-[78px] cursor-pointer bg-background-tip rounded-lg p-0 align-top hover:bg-[#0055e3] hover:text-[white]  transition-all"
                                            >
                                                <Link
                                                    className="m-0 flex h-full w-full flex-col items-center justify-center p-0"
                                                    to={"https://m7a7tqsztt.feishu.cn/wiki/ZxW6wZyAJicX4WkG0NqcWsbynde"}
                                                    target="_blank"
                                                >
                                                    <Outlined.BookOpenText className=" mx-auto w-5 h-5" />
                                                    <span className="block text-[12px] mt-[8px] font-bold">
                                                        {t("menu.bookopen")}
                                                    </span>
                                                </Link>
                                            </span>
                                        </Tooltip>
                                    </TooltipProvider>
                                </div>
                            </div>
                        )}
                    </div>
                    {/* Width comes from the flex row, not from 100vw: 100vw counts the
                    document scrollbar, so calc(100vw-184px) overshot the free space
                    by the scrollbar width and forced a horizontal document scrollbar
                    (which then cost vertical space and produced a second, outer scrollbar). */}
                    {/* Clip child backgrounds to the shared radius without creating a scroll container. */}
                    <div className={`flex-1 min-w-0 bg-background-main-content rounded-lg${hasInsetPanel ? " mr-4 mb-4 overflow-clip" : ""}`}>
                        <Suspense
                            fallback={
                                <div className="flex items-center justify-center h-full">
                                    <LoadingIcon />
                                </div>
                            }
                        >
                            <Outlet />
                        </Suspense>
                    </div>
                </div>
            </div>

            {/* // mobile */}
            <div className="fixed w-full h-full top-0 left-0 bg-[rgba(0,0,0,0.4)] sm:hidden text-sm z-50">
                <div className="w-10/12 bg-gray-50 mx-auto mt-[30%] rounded-xl px-4 py-10">
                    <p className=" text-sm text-center">{t("menu.forBestExperience")}</p>
                    {!appConfig.isPro && (
                        <div className="flex mt-8 justify-center gap-4">
                            <a href={"https://github.com/dataelement/bisheng"} target="_blank">
                                <GithubIcon className="side-bar-button-size mx-auto" />
                                Github
                            </a>
                            <a href={"https://m7a7tqsztt.feishu.cn/wiki/ZxW6wZyAJicX4WkG0NqcWsbynde"} target="_blank">
                                <Outlined.BookOpenText className="side-bar-button-size mx-auto" />{" "}
                                {t("menu.onlineDocumentation")}
                            </a>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}

const useLanguage = (user: User) => {
    const { t } = useTranslation();
    // APP_CONFIG.disableJa (config.js) hides Japanese from the switcher.
    const jaDisabled = !!(window as any).APP_CONFIG?.disableJa;
    const options: Record<string, string> = {
        "zh-Hans": t("menu.languageChinese"),
        "en-US": "English",
        ...(!jaDisabled && { ja: t("menu.languageJapanese") }),
    };
    // Source of truth for the displayed label is whatever i18next resolved
    // during init (which already honors disableJa).
    const initialLanguage = options[i18next.language] ? i18next.language : "zh-Hans";
    const [language, setLanguage] = useState(initialLanguage);
    useEffect(() => {
        const lang = user.user_id ? localStorage.getItem("i18nextLng") : null;
        if (lang) {
            const normalized = lang === "zh" ? "zh-Hans" : lang;
            setLanguage(options[normalized] ? normalized : initialLanguage);
        }
    }, [user]);

    const changLanguage = (ln: string) => {
        setLanguage(ln);
        localStorage.setItem("i18nextLng", ln);
        // workspace
        localStorage.removeItem("lang");
        document.cookie = `lang=${ln}; path=/; expires=${new Date(Date.now() + 365 * 24 * 60 * 60 * 1000).toUTCString()}`;
        i18next.changeLanguage(ln);
    };
    return {
        language,
        options,
        changLanguage,
        t,
    };
};
