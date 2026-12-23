// @ts-strict-ignore
import { Button, SearchInput, notification } from '@bisheng/ui';
import CardComponent from "@/components/bs-comp/cardComponent";
import AppAvator from "@/components/bs-comp/cardComponent/avatar";
import LabelShow from "@/components/bs-comp/cardComponent/LabelShow";
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { useBuildAppActions } from "./useBuildAppActions";
import AppTempSheet from "@/components/bs-comp/sheets/AppTempSheet";
import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";


import LoadMore from "@/components/bs-comp/loadMore";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";


import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";

import { userContext } from "@/contexts/userContext";
import { changeAssistantStatusApi, deleteAssistantApi } from "@/controllers/API/assistant";
import { createAssistantsApi, getAssistantDetailApi, saveAssistanttApi } from "@/controllers/API/assistant";
import { deleteFlowFromDatabase, getAppsApi, getFlowApi } from "@/controllers/API/flow";
import type { HostedAppActionResult } from "@/controllers/API/hostedApp";
import { copyReportTemplate, createWorkflowApi, getWorkflowCopySource, onlineWorkflow } from "@/controllers/API/workflow";
import { changeExternalApp, getExternalApp } from "@/controllers/API/externalApp";
import { handleUiRequest, showApiError } from "@/controllers/request";
import { AppNumType, AppType } from "@/types/app";
import { locationContext } from "@/contexts/locationContext";
import { HostedAppCard } from "./HostedAppCard";
import type { HostedAppActionKind } from "./useHostedAppActions";
import { HOSTED_APP_STATES, stateI18nKey } from "./hostedApp/types";
import { FlowType } from "@/types/flow";
import { useInfiniteCursorTable } from "@/util/hook";
import { generateUUID } from "@/utils";
import { Select, Tag } from "@bisheng/ui";
import { useContext,useEffect,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import CardSelectVersion from "./CardSelectVersion";
import CreateApp from "./CreateApp";
import CreateTemp from "./CreateTemp";
import { canManageAppTemplates } from "./templatePermissions";
import { useCreateTemp,useQueryLabels } from "./hook";

/**
 * 按应用上线(2)/下线(1)状态筛选，与后端 ``/api/v1/workflow/list?status=`` 一致。
 *
 * F054: with `hosted`, the options become the five hosted-application states
 * instead. They deliberately do NOT ride on `status` — that column is projected
 * 2/1 for the shared switch and the backend only honours those two values — so
 * the caller forwards the chosen value as the separate `app_state` parameter.
 */
export const SelectAppStatus = ({ defaultValue = 'all', hosted = false, onChange }: { defaultValue?: string; hosted?: boolean; onChange: (v: string) => void }) => {
    const [value, setValue] = useState(defaultValue)
    const { t } = useTranslation()
    const selectLabels = useSelectLabels()

    const options = [
        { value: 'all', label: t('build.allAppStatus') },
        ...(hosted ? HOSTED_APP_STATES.map(state => ({ value: state, label: t(stateI18nKey(state)) })) : [
            { value: '2', label: t('build.online') },
            { value: '1', label: t('build.offline') },
        ]),
    ]

    return (
        <Select
            {...selectLabels}
            aria-label={t('tenant.statusFilter')}
            className="max-w-36 min-w-[9rem]"
            placeholder={t('build.allAppStatus')}
            options={options}
            value={value}
            onChange={(v) => {
                if (v == null || String(v) === value) return
                onChange(String(v))
                setValue(String(v))
            }}
        />
    )
}

/**
 * `includeHosted` is opt-in on purpose: this component is also the template
 * manager's type picker (`appTemps.tsx`), and templates have no hosted-app
 * flavour — an unconditional third option would navigate that page to a 404.
 */
export const SelectType = ({ all = false, includeHosted = false, includeExternal = false, includeCopy = false, defaultValue = 'all', onChange }) => {
    const [value, setValue] = useState<string>(defaultValue)
    const { t } = useTranslation();
    const selectLabels = useSelectLabels()

    const options: { label: string; value: string }[] = [
        { label: t('build.workflow'), value: AppType.FLOW },
        { label: t('build.assistant'), value: AppType.ASSISTANT },
    ];

    if (includeCopy) {
        options.push({ label: t('build.copyableWorkflows'), value: 'copyable' });
    }

    if (includeExternal) options.push({ label: t('flow:externalApp'), value: AppType.EXTERNAL });

    if (includeHosted) {
        options.push({ label: t('hostedApp.typeName'), value: AppType.HOSTED_APP });
    }

    if (all) {
        options.unshift({ label: t('build.allAppTypes'), value: 'all' });
    }


    return <Select
        {...selectLabels}
        aria-label={t('build.appTypeFilter')}
        className="max-w-32"
        placeholder={t('build.allAppTypes')}
        options={options}
        value={value}
        onChange={(v) => {
            if (v == null || String(v) === value) return
            onChange(String(v))
            setValue(String(v))
        }}
    />
}

interface LabelFilterSelectProps {
    options: { label: string; value: number | string | null }[]
    value: number | string | null
    onChange: (value: number | string) => void
}

/** Tag filter of the app list; -1 is the "all tags" row added by useQueryLabels. */
function LabelFilterSelect({ options, value, onChange }: LabelFilterSelectProps) {
    const { t } = useTranslation()
    const selectLabels = useSelectLabels()

    return <Select
        {...selectLabels}
        aria-label={t('chat.filterLabel')}
        className="w-52"
        showSearch
        placeholder={t('chat.allLabels')}
        options={options
            .filter(o => o.value != null && o.value !== '')
            .map(o => ({ value: o.value as number | string, label: o.label }))}
        value={value || null}
        onChange={(v) => { if (v != null) onChange(v) }}
    />
}

const TypeNames = {
    5: AppType.ASSISTANT,
    10: AppType.FLOW,
    35: AppType.HOSTED_APP
}

/**
 * A row of the app list. The endpoint projects all three application types onto
 * one column set, so `flow_type` (and, for hosted apps, `app_state`) is what
 * tells them apart.
 */
type AppListRow = FlowType & {
    flow_type?: number
    user_id?: number
    /** F054 only — the five-state application state. */
    pending?: boolean
    allowed_actions?: string[]
    app_state?: string
    version_list?: { id: string | number }[]
}

export default function Apps() {
    const { t, i18n } = useTranslation()
    // useErrorPrompt();

    useEffect(() => {
        i18n.loadNamespaces('flow');
    }, [i18n]);
    const { user } = useContext(userContext);
    const { appConfig } = useContext(locationContext);
    const navigate = useNavigate()
    // F054: the third type only exists where the app-factory runtime layer is
    // deployed. Deployment-level flag, read from /api/v1/env.
    const hostedAppEnabled = !!appConfig.appRuntimeEnabled
    const [typeFilter, setTypeFilter] = useState<string>(AppType.ALL)
    const copyView = typeFilter === 'copyable'
    const hostedSelected = hostedAppEnabled && typeFilter === AppType.HOSTED_APP

    // Build page lists apps the user can manage. Backend treats managed=true
    // as "filter by edit" (admins still see everything via the admin
    // short-circuit).
    // F027: cursor-based infinite scroll; `total` / `page` / `setPage` are gone.
    // `managed: true` is seeded via initial param so it flows through every
    // request automatically; `filterData({tag_id|type|status: ...})` then
    // mutates paramsRef and triggers a fresh first-page load.
    const { data: dataSource, loading, hasMore, search, reload, loadMore, filterData, refreshData } = useInfiniteCursorTable<FlowType>(
        { pageSize: 14, cancelLoadingWhenReload: true, managed: true },
        (param) => getAppsApi({
            cursor: param.cursor,
            pageSize: param.pageSize,
            keyword: param.keyword,
            tag_id: param.tag_id,
            type: param.type,
            status: param.status,
            app_state: param.app_state,
            managed: param.managed,
        }),
    )

    // Permission management state
    const [permDialogOpen, setPermDialogOpen] = useState(false);
    const [permTarget, setPermTarget] = useState<{ id: string; name: string; type: string } | null>(null);
    const appRows = dataSource as AppListRow[];
    const appActions = useBuildAppActions();
    const canRead = (id: string | number) => appRows.some(item => String(item.id) === String(id));
    const canEdit = (item: AppListRow) => appActions.can(item, 'edit');
    const canPublish = (item: AppListRow) => appActions.can(item, 'publish');
    const canUnpublish = (item: AppListRow) => appActions.can(item, 'unpublish');
    const canManage = (item: AppListRow) => appActions.can(item, 'manage_permission');
    const canDelete = (item: AppListRow) => appActions.can(item, 'delete');
    const visibleApps = appRows;

    const canManageTemplates = canManageAppTemplates(user);
    // Application creation and template management have separate permissions.
    // Only global super admins bypass the role menu permission.
    const canCreateApp =
        user.role === 'admin' ||
        (user.web_menu || []).includes('create_app');

    // The separate copy view always reads a credential-free source.
    const canCopy = (item: AppListRow) => canCreateApp && canRead(item.id)
        && (item.flow_type !== AppNumType.FLOW || copyView || canEdit(item));

    const [copyingId, setCopyingId] = useState<string | number | null>(null);

    const handleCopyApp = async (item: any) => {
        if (!canCopy(item) || copyingId) return;
        setCopyingId(item.id);
        try {
            if (item.flow_type === AppNumType.ASSISTANT) {
                const detail = await getAssistantDetailApi(String(item.id), 'v1');
                if (!detail) return;
                const newName = `${detail.name}-${generateUUID(5)}`;
                const created = await createAssistantsApi(newName, detail.prompt || '', detail.logo || '');
                if (!created?.id) return;
                await saveAssistanttApi({
                        ...detail,
                        id: created.id,
                        name: newName,
                        flow_list: (detail.flow_list || []).map((f: { id: string }) => f.id),
                        tool_list: (detail.tool_list || []).map((tool: { id: number }) => tool.id),
                        knowledge_list: (detail.knowledge_list || []).map((k: { id: number }) => k.id),
                        guide_question: (detail.guide_question || []).filter(Boolean),
                        logo: detail.logo || '',
                    });
                reload();
                return;
            }
            const flow = copyView
                ? await getWorkflowCopySource(String(item.id))
                : await getFlowApi(String(item.id));
            if (!flow) return;
            if (item.flow_type === AppNumType.FLOW) {
                const payload = JSON.parse(JSON.stringify(flow)) as typeof flow;
                payload.name = `${flow.name}-${generateUUID(5)}`;
                if (payload.data?.source) delete payload.data.source;
                if (payload.data?.nodes?.length) {
                    for (const node of payload.data.nodes) {
                        await copyReportTemplate(node.data);
                    }
                }
                delete (payload as any).id;
                const res = await createWorkflowApi(payload.name, payload.description || '', payload.logo || '', payload);
                if (res?.id) {
                    reload();
                    navigate(`/flow/${res.id}`);
                }
                return;
            }
        } finally {
            setCopyingId(null);
        }
    };

    const handleOpenPermission = (item: any) => {
        // A missing entry falls back to 'workflow', which opens the dialog
        // against the wrong resource type and paints it red with 19003.
        const typeMap = { 5: 'assistant', 10: 'workflow', 35: 'app', 40: 'app' };
        setPermTarget({ id: String(item.id), name: item.name, type: typeMap[item.flow_type] || 'workflow' });
        setPermDialogOpen(true);
    };

    const { open: tempOpen, tempType, flowRef, toggleTempModal } = useCreateTemp()

    // on/off line
    const handleCheckedChange = async (checked, data) => {
        const result = await appActions.load(data);
        if (result.hasError) return false;
        if (!result.actions.includes(checked ? 'publish' : 'unpublish')) {
            notification.open({ type: 'warning', description: t('build.noPermissionToPublish', { type: typeCnNames[data.flow_type] }) });
            return false;
        }
        if (data.flow_type === 5) {
            return changeAssistantStatusApi(data.id, checked ? 2 : 1).then(res => {
                if (res === null) {
                    refreshData((item) => item.id === data.id, { status: checked ? 2 : 1 })
                }
                return res
            })
        } else if (data.flow_type === 10) {
            return onlineWorkflow(data, checked ? 2 : 1).then(res => {
                if (res) {
                    refreshData((item) => item.id === data.id, { status: checked ? 2 : 1 })
                }
                return res
            })
        }
    }

    // A hosted-app action answers with the state it left the app in. Patch the
    // row from that answer *before* refetching: taking one offline waits on
    // `docker stop` (~10s), and the list request that follows is another round
    // trip on top — long enough for the card to look like nothing happened.
    // Failures re-sync too (`result` is null): a rejected action is usually one
    // that already landed, which is exactly the case that used to need F5.
    const handleHostedAppChanged = (kind: HostedAppActionKind, result: HostedAppActionResult | null) => {
        if (kind !== 'delete' && result?.app_id && result.state) {
            refreshData(
                (row) => String(row.id) === String(result.app_id),
                { status: result.state === 'online' ? 2 : 1, app_state: result.state } as Partial<FlowType>,
            )
        }
        reload()
    }

    const typeCnNames = {
        5: t('build.assistant'),
        10: t('build.workflow'),
        35: t('hostedApp.typeName')
    }

    const handleDelete = (data) => {
        const descMap = {
            1: t('build.confirmDeleteSkill'),
            10: t('build.confirmDeleteFlow'),
            5: t('build.confirmDeleteAssistant')
        }
        bsConfirm({
            desc: descMap[data.flow_type],
            okTxt: t('delete'),
            onOk(next) {
                const promise = data.flow_type == 5 ? deleteAssistantApi(data.id) : deleteFlowFromDatabase(data.id)
                return promise.then(() => { reload(); next() });
            }
        })
    }


    const confirmCopy = (item: AppListRow) => {
        bsConfirm({
            title: t('build.copyWorkflowTitle', { name: item.name }),
            desc: t('build.copyWorkflowNotice'),
            okTxt: t('flow:copy'),
            variant: 'default',
            async onOk(next) {
                await handleCopyApp(item);
                next();
            }
        });
    };

    const handleSetting = async (data) => {
        const result = await appActions.load(data);
        if (result.hasError) return;
        if (data.flow_type === AppNumType.HOSTED_APP) {
            return navigate(`/build/apps/${data.id}`)
        }
        if (!result.actions.includes('edit')) {
            return notification.open({ type: 'warning', description: String(t('build.editPermissionRequired')) })
        }
        if (data.flow_type === 5) {
            navigate(`/assistant/${data.id}`, { state: { flow: data } })
        } else {
            navigate(`/flow/${data.id}`, { state: { flow: data } })
        }
    }

    const createAppModalRef = useRef(null)
    const externalCard = (item: AppListRow) => {
        const id = String(item.id)
        const can = (action: string) => item.allowed_actions?.includes(action)
        const online = item.app_state === 'online'
        const act = async (action: 'publish' | 'withdraw' | 'stop' | 'resume' | 'delete') => {
            try {
                const revision = action === 'publish' ? (await getExternalApp(id)).revision : undefined
                await changeExternalApp(id, action, revision)
            } catch (err) {
                showApiError(err)
            } finally {
                reload()
            }
            return false
        }
        const edit = async () => {
            if (!can('edit')) return notification.open({ type: 'warning', description: t('build.editPermissionRequired') })
            try {
                const detail = await getExternalApp(id)
                createAppModalRef.current?.edit(AppType.EXTERNAL, detail)
            } catch (err) {
                showApiError(err)
            }
        }
        return <CardComponent key={id} id={id} data={item} type={AppType.EXTERNAL}
            title={item.name} description={item.description} user={item.user_name}
            currentUser={user} creatorId={item.user_id} isAdmin={user.role === 'admin'}
            logo={<AppAvator id={item.name} flowType={item.flow_type} url={item.logo} />}
            onClick={edit} checked={online} showCopy={false}
            showSwitch={online || item.app_state === 'stopped'}
            canSwitch={online ? can('unpublish') : !item.pending && can('publish')}
            onCheckedChange={checked => act(checked ? 'resume' : 'stop')}
            onPermission={can('manage_permission') ? handleOpenPermission : undefined}
            onDelete={can('delete') ? () => bsConfirm({
                desc: t('flow:externalDelete', { name: item.name }), okTxt: t('delete'),
                async onOk(next) { await act('delete'); next() },
            }) : undefined}
            deleteDisabledHint={online ? t('hostedApp.actions.deleteBlockedHint') : undefined}
            headSelecter={item.pending ? <>
                <Tag size="small">{t('flow:externalPending')}</Tag>
                {can('publish') && <Button variant="text" onClick={e => { e.stopPropagation(); void act('withdraw') }}>
                    {t('flow:externalWithdraw')}
                </Button>}
            </> : can('edit') && can('publish') && <Button variant="text" onClick={e => {
                e.stopPropagation()
                void act('publish')
            }}>{t('flow:externalPublish')}</Button>}
            labelPannel={<LabelShow data={item} user={user} type={AppNumType.HOSTED_APP} all={filteredOptions} onChange={refetchLabels} />}
            footer={<Tag size="small">{t('flow:externalApp')}</Tag>}
        />
    }
    const handleCreateApp = async (type, tempId = 0, item?: any) => {
        createAppModalRef.current.open(type, tempId);
    }

    const { selectLabel, setSelectLabel, filteredOptions, allOptions, refetchLabels } = useQueryLabels(t)
    const handleLabelSearch = (id) => {
        setSelectLabel(allOptions.find(l => l.value === id))
        filterData({ tag_id: id })
    }

    const tempTypeRef = useRef(null)
    return <div className="h-full relative">
        <div className="px-10 py-10 h-full overflow-y-scroll scrollbar-hide relative bg-[#f8f8f8] dark:bg-background-main border-t">
            <div className="flex gap-4">
                <SearchInput className="w-64" data-testid="build-app-search" placeholder={t('build.searchApp')} onChange={(e) => search(e.target.value)}></SearchInput>
                <SelectType all includeExternal includeHosted={hostedAppEnabled} includeCopy={canCreateApp} onChange={(v) => {
                    const type = v === 'copyable' ? AppType.FLOW : v
                    tempTypeRef.current = type
                    setTypeFilter(v)
                    // Switching type resets the state filter: `status` and
                    // `app_state` are two different columns and leaving the
                    // previous one set would silently narrow the new list.
                    filterData({ type, managed: v !== 'copyable', status: undefined, app_state: undefined })
                }} />
                <SelectAppStatus
                    key={typeFilter}
                    hosted={hostedSelected}
                    onChange={(v) => {
                        filterData(hostedSelected
                            ? { app_state: v === 'all' ? undefined : v, status: undefined }
                            : { status: v === 'all' ? undefined : Number(v), app_state: undefined })
                    }}
                />
                <LabelFilterSelect
                    options={allOptions}
                    value={selectLabel.value}
                    onChange={handleLabelSearch}
                />
                {canManageTemplates && (
                    <Button variant="text" className="hover:bg-gray-50 flex gap-2 dark:hover:bg-[#34353A] ml-auto" onClick={() => navigate(`/build/temps/${tempTypeRef.current && tempTypeRef.current !== AppType.ALL && tempTypeRef.current !== AppType.HOSTED_APP && tempTypeRef.current !== AppType.EXTERNAL ? tempTypeRef.current : AppType.FLOW}`)} color="default"><Outlined.MoveToFolder className="dark:text-slate-50" />{t('build.manageAppTemplates')}</Button>
                )}
            </div>
            <div className="mt-6 flex gap-2 flex-wrap pb-20" aria-busy={loading}>
                        {canCreateApp && (
                            <AppTempSheet onSelect={handleCreateApp} onCustomCreate={handleCreateApp}>
                                <CardComponent<FlowType>
                                    data={null}
                                    type='assist'
                                    testId="app-create-card"
                                    title={t('log.createBuild')}
                                    description={(<>
                                        <p><p>{t('build.provideSceneTemplates')}</p></p>
                                    </>)}
                                ></CardComponent>
                            </AppTempSheet>
                        )}
                        {loading && !visibleApps.length && (
                            <SkeletonGroup label={t('bench.loading')} className="contents">
                                {Array.from({ length: canCreateApp ? 5 : 6 }, (_, index) => (
                                    <div key={index} className="flex h-[316px] w-[320px] flex-col gap-4 rounded-md bg-card p-5">
                                        <Skeleton width={24} height={24} radius={6} />
                                        <Skeleton width="56%" height={16} />
                                        <Skeleton width="90%" />
                                        <Skeleton width="72%" />
                                        <div className="mt-auto"><Skeleton width="40%" /></div>
                                    </div>
                                ))}
                            </SkeletonGroup>
                        )}
                        {
                            visibleApps.map((item) => copyView ? (
                                canCreateApp && item.flow_type === AppNumType.FLOW && (
                                    <CardComponent<FlowType>
                                        key={item.id}
                                        id={item.id}
                                        data={item}
                                        type={AppType.FLOW}
                                        title={item.name}
                                        logo={<AppAvator id={item.name} flowType={item.flow_type} url={item.logo} />}
                                        description={item.description}
                                        user={item.user_name}
                                        showSwitch={false}
                                        onClick={() => confirmCopy(item)}
                                        showCopy
                                        onCopy={() => confirmCopy(item)}
                                    />
                                )
                            ) : item.flow_type === AppNumType.EXTERNAL ? externalCard(item) : item.flow_type === AppNumType.HOSTED_APP ? (
                                <HostedAppCard
                                    key={item.id}
                                    item={item}
                                    currentUser={user}
                                    isAdmin={user.role === 'admin'}
                                    onPermission={handleOpenPermission}
                                    onChanged={handleHostedAppChanged}
                                    actions={appActions.actions(item)}
                                    onLoadActions={() => appActions.load(item)}
                                    menuLoading={appActions.loading(item)}
                                    menuError={appActions.error(item)}
                                    labelPannel={
                                        <LabelShow
                                            data={item}
                                            user={user}
                                            type={item.flow_type}
                                            all={filteredOptions}
                                            onChange={refetchLabels}>
                                        </LabelShow>
                                    }
                                />
                            ) : (
                                <CardComponent<FlowType>
                                    key={item.id}
                                    data={item}
                                    id={item.id}
                                    testId="build-app-card"
                                    logo={<AppAvator id={item.name} flowType={item.flow_type} url={item.logo} />}
                                    type={TypeNames[item.flow_type]}
                                    edit={canEdit(item)}
                                    // edit={item.write}
                                    title={item.name}
                                    isAdmin={user.role === 'admin'}
                                    description={item.description}
                                    checked={item.status === 2}
                                    user={item.user_name}
                                    creatorId={item.user_id}
                                    currentUser={user}
                                    onClick={handleUiRequest(() => handleSetting(item))}
                                    // onSwitchClick={() => {
                                    //     !item.write && item.status !== 2 && message({
                                    //         description: t('build.noPermissionToPublish', { type: typeCnNames[item.flow_type] }),
                                    //         variant: 'warning'
                                    //     })
                                    // }}
                                    canAddTemplate={canManageTemplates && canRead(item.id)}
                                    onAddTemp={canManageTemplates ? toggleTempModal : undefined}
                                    onCheckedChange={handleCheckedChange}
                                    onDelete={canDelete(item) ? handleDelete : undefined}
                                    onSetting={handleUiRequest(handleSetting)}
                                    onMenuOpen={(row) => { void appActions.load(row); }}
                                    menuLoading={appActions.loading(item)}
                                    menuError={appActions.error(item)}
                                    onPermission={canManage(item) ? handleOpenPermission : undefined}
                                    showSwitch={item.write || (item.status === 2 ? canUnpublish(item) : canPublish(item))}
                                    canSwitch={true}
                                    showCopy={canCopy(item)}
                                    onCopy={canCopy(item) ? handleUiRequest(handleCopyApp) : undefined}
                                    headSelecter={(
                                        item.flow_type === AppNumType.FLOW ? <CardSelectVersion
                                            showPop={item.status !== 2}
                                            data={item}
                                            onLoadActions={() => appActions.load(item)}
                                        /> : null)}
                                    labelPannel={
                                        <LabelShow
                                            data={item}
                                            user={user}
                                            type={item.flow_type}
                                            all={filteredOptions}
                                            onChange={refetchLabels}>
                                        </LabelShow>
                                    }
                                    footer={
                                        <span className="absolute bottom-0 right-0"><Tag size="small" color={item.flow_type === AppNumType.ASSISTANT ? "warning" : "brand"}>
                                            {typeCnNames[item.flow_type]}
                                        </Tag></span>
                                    }
                                ></CardComponent>
                            ))
                        }
            </div>
            {/* F027: infinite-scroll trigger lives INSIDE the scroll container
                (the `overflow-y-scroll` div above). Placing it outside the
                scroll parent makes IntersectionObserver miss in-container
                scroll events and the cursor pagination stalls after page 2. */}
            {hasMore && <LoadMore onScrollLoad={loadMore} />}
        </div>
        {/* add template */}
        <CreateTemp flow={flowRef.current} type={tempType} open={tempOpen} setOpen={() => toggleTempModal()} onCreated={() => { }} ></CreateTemp>
        {/* footer */}
        <div className="flex justify-between absolute bottom-0 left-0 w-full bg-[#f8f8f8] dark:bg-background-main h-16 items-center px-10 z-20">
            <div className="flex items-center gap-2">
                <p className="text-sm text-muted-foreground break-keep">{t('build.manageYourApplications')}</p>
            </div>
            {/* F027: legacy AutoPagination slot — infinite scroll trigger
                moved INSIDE the scroll container above; this bar now only
                holds the "manage your applications" caption. */}
        </div>
        {/* create flow&assistant */}
        <CreateApp ref={createAppModalRef} onSave={() => reload()} />
        {/* Permission management dialog */}
        {permTarget && (
            <PermissionDialog
                open={permDialogOpen}
                onOpenChange={setPermDialogOpen}
                resourceType={permTarget.type as any}
                resourceId={permTarget.id}
                resourceName={permTarget.name}
            />
        )}
    </div>
};
