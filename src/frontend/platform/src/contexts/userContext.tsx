// @ts-strict-ignore
import { requestHostAuthRenewal } from '@bisheng/api-client';
import { useQueryClient } from '@tanstack/react-query';
import { useAuthSessionStore } from '@/store/authSessionStore';
import { Alert, notification } from '@bisheng/ui';
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";

import { resolveAdminLandingPath, resolveRoutePermissions } from "@/routes";
import { getLoginReturnTo, isOAuthConsentPath } from "@/utils/loginReturnTo";
import { getWorkspaceClientUrl } from "@/utils/workspaceUrl";
import i18next from "i18next";
import { ReactNode, createContext, useCallback, useLayoutEffect, useState } from "react";
import { useCurrentIdentityRefresh, type CurrentIdentity } from '@/hooks/useCurrentIdentityRefresh';
import { delComponentApi, getComponents, overridComponent, saveComponent } from "../controllers/API";
import { LoadingIcon } from "../components/bs-icons/loading";
import { getUserInfo, logoutApi } from "../controllers/API/user";
import { getOnboardingState } from "../controllers/API/onboarding";
import { platformAuth, markSessionKickAck, requestInterceptor } from "../controllers/request";
import { User } from "../types/api/user";

type userContextType = {
    user: any; // {} loading null login
    setUser: (newState: User) => void;
    savedComponents: any;
    addSavedComponent: (newCom: any, overrid: boolean, rename?: boolean) => Promise<any>;
    checkComponentsName: (name: string) => boolean;
    delComponent: (name: string) => void;
}

// const userInfoLocalStr = localStorage.getItem('UUR_INFO')
const initialValue = {
    user: {}, // userInfoLocalStr ? JSON.parse(atob(userInfoLocalStr)) : null,
    setUser: () => { },
    savedComponents: [],
    addSavedComponent: () => null,
    checkComponentsName: () => false,
    delComponent: () => { }
}

export const userContext = createContext<userContextType>(initialValue);

export function UserProvider({ children }: { children: ReactNode }) {
    const queryClient = useQueryClient();
    const authPhase = useAuthSessionStore(state => state.phase);
    const [startupReady, setStartupReady] = useState(false);
    const [sessionChanged, setSessionChanged] = useState(false);
    const [user, setUser] = useState<any>(initialValue.user);
    const [savedComponents, setSavedComponents] = useState([]);
    const handleIdentityRefresh = useCallback((identity: CurrentIdentity) => {
        setUser((previous: Partial<User> | null) => {
            if (previous?.user_id !== identity.user_id) return previous;
            const { user_name, external_id, avatar } = identity;
            if (previous.user_name === user_name && previous.external_id === external_id && previous.avatar === avatar) return previous;
            return { ...previous, user_name, external_id, avatar };
        });
    }, []);
    useCurrentIdentityRefresh(user, handleIdentityRefresh);

    const loadComponents = async () => {
        const res = await getComponents()
        setSavedComponents(res)
    }

    // 重名校验
    const checkComponentsName = (name: string) => {
        return savedComponents.some(item => item.name === name)
    }

    const addSavedComponent = (component: any, overrid: boolean, rename: boolean = true) => {
        // return delComponent(component.type)
        const nodeName = component.node.display_name
        const newNode = {
            ...component, node: { ...component.node, official: false }
        }

        const data = {
            name: nodeName,
            data: newNode,
            description: ''
        }
        // 覆盖
        if (overrid) {
            return overridComponent(data).then(res => {
                setSavedComponents((comps =>
                    comps.map(comp =>
                        comp.name === data.name ? data : comp
                    )
                ))
            })
        } else {
            // 重命名
            if (rename) {
                const regex = /\((\d+)\)$/;
                do {
                    const match = data.name.match(regex);
                    if (match) {
                        // 如果找到匹配项，将数字提取出来，转换成数字类型，并加1
                        const num = parseInt(match[1], 10) + 1;
                        data.name = data.name.replace(regex, `(${num})`);
                    } else {
                        data.name += "(1)";
                    }
                } while (savedComponents.some(item => item.name === data.name))
            }
            return saveComponent(data).then(sucess => {
                sucess && setSavedComponents([...savedComponents, data])
            })
        }
    }

    // del
    const delComponent = (name) => {
        delComponentApi(name).then(res => {
            setSavedComponents(comps => comps.filter(item => item.name !== name))
        })
    }


    useLayoutEffect(() => {
        // 链接ar参数存cookie（免登录接口）
        const cookie = location.search.match(/(?<=token=)[^&]+/g)?.[0]
        if (cookie && !platformAuth.native) {
            document.cookie = `access_token_cookie=${cookie}; path=/`;
            localStorage.setItem('isLogin', '1')
            location.href = location.origin + location.pathname;
            return
        }
        // record workspace auth
        const search = location.search;
        const params = new URLSearchParams(search);
        const error = params.get('error');
        if (error) {
            window.url_error = error;
        }

        // Kicked off by another device: acknowledge-only confirm, then logout.
        requestInterceptor.remoteLoginFuc = (msg) => {
            const finishLogout = () => {
                const thirdPartyLogoutUrl = localStorage.getItem('THIRD_PARTY_LOGOUT_URL')
                localStorage.removeItem('isLogin')
                localStorage.removeItem('ws_token')
                localStorage.removeItem('UUR_INFO')
                if (thirdPartyLogoutUrl) {
                    window.location.href = thirdPartyLogoutUrl
                    return
                }
                setUser(null)
                const base = (__APP_ENV__.BASE_URL || '').replace(/\/$/, '')
                const path = (location.pathname.replace(base, '') || '/')
                const onLoginPage = path === '/' || path === '/admin-login'
                // Reloading the login page re-fires /user/info with the old cookie
                // and pops the dialog again. Stay put when already there.
                if (!onLoginPage) {
                    window.location.href = `${base}/`
                }
            }
            bsConfirm({
                title: i18next.t('sessionKickedTitle'),
                desc: msg,
                okTxt: i18next.t('gotIt'),
                hideCancel: true,
                showClose: false,
                onOk: (next) => {
                    markSessionKickAck()
                    logoutApi().catch(() => undefined).finally(() => {
                        next()
                        finishLogout()
                    })
                },
            })
        }
        let identityEpoch = 0;
        const loadIdentity = () => {
            const epoch = ++identityEpoch;
            let restored = false;
            return platformAuth.initialize(true).then(session => {
                if (epoch !== identityEpoch) throw new Error('Identity changed');
                useAuthSessionStore.setState({ phase: platformAuth.hostPending ? 'host' : 'loading', session });
                restored = true;
                return session && !platformAuth.hostPending ? getUserInfo() : null;
            }).then(async res => {
                if (epoch !== identityEpoch) return;
                if (!res) { setUser(null); return; }
                setUser(res.user_id ? res : null)
                const { user_id } = res;
                // Apply the same Child Admin compatibility grants used by the route layer.
                const web_menu: string[] = resolveRoutePermissions(res);

                localStorage.setItem('UUR_INFO', user_id ? String(user_id) : '');
                // if (user_id) loadComponents();
                // 是否有访问后台权限
                if (/^(\/\w+)?\/chat/.test(location.pathname)) return
                // Desktop consent is available to ordinary platform identities.
                if (location.pathname === '/desktop-login' || getLoginReturnTo()) return
                // OAuth consent authenticates ordinary users without granting admin access.
                if (isOAuthConsentPath()) return

                const BASE_URL = __APP_ENV__.BASE_URL

                // v2.5 角色菜单使用 admin 作为管理端父级；旧数据可能仍为 backend（WebMenuResource 遗留）
                const adminMenuKeys = new Set([
                    'backend',
                    'admin',
                    'board',
                    'model',
                    'log',
                    'knowledge',
                    'build',
                    'plugin_workbench',
                    'evaluation',
                    'system_config',
                    'mark_task',
                ])
                // 部门管理员在 v2.5 允许进入管理端（至少可管理其权限范围内数据）；
                // 仅依赖 web_menu 会把这类账号误判成无权限（error=90001）。
                const canAccessPlatform =
                    res.has_admin_console
                    ?? (
                        res.role === 'admin'
                        || Boolean(res.is_department_admin)
                        || Boolean(res.can_manage_user_groups)
                        || web_menu.some((k: string) => adminMenuKeys.has(k))
                    )
                if (!canAccessPlatform) {
                    // Check if the user can at least access the workspace client.
                    // If neither platform nor workspace is accessible, redirect to /403
                    // to avoid a back-and-forth redirect loop between the two apps.
                    const canAccessWorkspace =
                        res.has_workbench
                        ?? (
                            web_menu.includes('workstation')
                            || web_menu.includes('frontend')
                        )
                    if (!canAccessWorkspace) {
                        history.pushState(null, '', BASE_URL + '/403')
                        return
                    }
                    notification.open({ type: 'error', description: String(i18next.t('menu.noAdminConsoleAccess') ?? '') })
                    // Hard-navigate to the workspace client. Must NOT use history.back()
                    // here: under the SSO flow the previous history entry is the IdP /
                    // portal page, so "going back" silently re-triggers SSO and produces
                    // an infinite redirect loop for non-admin users. replace() also drops
                    // the un-usable platform URL from history.
                    window.location.replace(getWorkspaceClientUrl('/'))
                    return
                }

                const pathName = location.pathname.replace(BASE_URL, '');

                // F001 AC-01: a global super admin landing on the admin console while the setup guide
                // is pending goes to the guide. A failed state read must not block the login.
                if (pathName === '/admin' && res.is_global_super) {
                    const onboarding = await getOnboardingState(true).catch(() => null);
                    if (epoch !== identityEpoch) return;
                    if (onboarding?.status === 'pending') {
                        history.pushState(null, '', BASE_URL + '/onboarding');
                        return;
                    }
                }

                // Jump to the route based on permissions
                if (pathName === '/admin') {
                    const adminApprovalMode = Boolean(res.menu_approval_mode_admin ?? res.menu_approval_mode);
                    const target = resolveAdminLandingPath(web_menu, adminApprovalMode);
                    history.pushState(null, '', BASE_URL + target);
                } else {
                    // 403
                    const MENU_KEY_MAP: Record<string, string> = {
                        '/dashboard': 'board',
                        '/build/plugins': 'plugin_workbench',
                        '/build/apps': 'build',
                        '/filelib': 'knowledge',
                        '/dataset': 'dataset',
                        '/model/management': 'model',
                        '/model/credits': 'model',
                        '/dsh': 'sys',
                        '/evaluation': 'evaluation',
                        '/label': 'mark_task',
                        '/log': 'log',
                    }
                    const normalizedPath = pathName.replace(/\/+$/, '') || '/'
                    let menuName = MENU_KEY_MAP[normalizedPath]
                    if (!menuName && normalizedPath.startsWith('/label')) {
                        menuName = 'mark_task'
                    }
                    if (!menuName && normalizedPath.startsWith('/log')) {
                        menuName = 'log'
                    }
                    if (
                        menuName
                        && res.role !== 'admin'
                        && !web_menu.includes(menuName)
                        && !(res.menu_approval_mode_admin ?? res.menu_approval_mode)
                    ) {
                        history.pushState(null, '', BASE_URL + '/403');
                    }
                }
            }).catch(e => {
                if (epoch !== identityEpoch) return;
                if (!restored || e?.retryable || e?.kind === 'network' || e?.kind === 'timeout' || e?.httpStatus >= 500) {
                    useAuthSessionStore.setState({ phase: 'unavailable' });
                }
                setUser(null)
            }).finally(() => {
                if (epoch !== identityEpoch) return;
                // Identity and landing-route selection must finish before mounting routes.
                if (useAuthSessionStore.getState().phase === 'loading') {
                    useAuthSessionStore.setState({ phase: 'ready' });
                }
                setStartupReady(true);
            })
        };
        void loadIdentity();
        const unsubscribe = platformAuth.subscribe(event => {
            if (!event) return;
            if (event.type === 'refresh') {
                if (platformAuth.native) useAuthSessionStore.setState({ session: platformAuth.snapshot });
                return;
            }
            if (platformAuth.requiresReload) {
                ++identityEpoch;
                void queryClient.cancelQueries();
                setSessionChanged(true);
                return;
            }
            ++identityEpoch;
            void queryClient.cancelQueries();
            queryClient.clear();
            setUser(null);
            if (platformAuth.native) {
                setSavedComponents([]);
                useAuthSessionStore.setState({ phase: 'unavailable', session: null });
                return;
            }
            useAuthSessionStore.setState({ phase: event.type === 'login' ? 'loading' : 'ready', session: null });
            if (event.type === 'logout') setStartupReady(true);
            if (event.type === 'login') void loadIdentity();
        });
        return () => { ++identityEpoch; unsubscribe(); };
    }, [queryClient])

    return (
        <userContext.Provider
            value={{
                user, setUser, savedComponents, checkComponentsName, delComponent, addSavedComponent
            }}
        >
            {sessionChanged && <Alert type="warning" description={String(i18next.t('platformAuth.sessionChanged'))}
                actions={[{ label: String(i18next.t('platformAuth.reload')), onClick: () => location.reload() }]} />}
            <div className="contents" {...(sessionChanged ? { inert: '' } : {})}>
            {startupReady && authPhase === 'ready' ? children : (authPhase === 'unavailable' || authPhase === 'host') ? <div role="status">
                {String(i18next.t(authPhase === 'host' || platformAuth.requiresHost ? 'platformAuth.hostReconnect' : 'platformAuth.serviceUnavailable'))}
                <button type="button" onClick={() => authPhase === 'host' ? requestHostAuthRenewal() : location.reload()}>{String(i18next.t('platformAuth.retry'))}</button>
            </div> : <div className='absolute w-full h-full top-0 left-0 flex justify-center items-center'>
                <LoadingIcon className="size-20 max-w-none text-primary" />
            </div>}
            </div>
        </userContext.Provider>
    );
}
