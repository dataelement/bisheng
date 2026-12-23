// @ts-strict-ignore
import { Alert, Button, Dropdown, DropdownItem, SearchInput, Skeleton, SkeletonGroup, Tooltip, notification, toast } from '@bisheng/ui';
import { Outlined } from "bisheng-icons";


import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { useLazyResourceActions } from "@/components/bs-comp/permission/useResourceActions";
import { Accordion } from "@/components/bs-ui/accordion";



import { userContext } from "@/contexts/userContext";
import { refreshMcpApi } from "@/controllers/API/assistant";
import { getToolPricingApi } from "@/controllers/API/toolPricing";
import { getToolEditDetailApi, getToolsApi, getUsageModesMigratingApi, setToolUsageModeApi } from "@/controllers/API/tools";
import { managementRequestScope } from "@/controllers/managementScope";
import { handleUiRequest, showApiError } from "@/controllers/request";
import { ToolUsageHelp, ToolUsageSelect, toolUsageOf, type ToolUsage } from "@/components/LinSight/ToolUsageSelect";
import { useDshBrowserConfig } from "@/hooks/useDshBrowserConfig";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CpuIcon,Sparkles,Star,User } from "lucide-react";
import { useCallback,useContext,useEffect,useLayoutEffect,useMemo,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import McpServerDialog from "./EditMcp";
import EditTool from "./EditTool";
import ToolItem, { toolGroupKey } from "./ToolItem";
import { ToolPriceDialog, type PricedToolChild } from "./ToolPriceDialog";
import ToolSet from "./ToolSet";
import { SkillManagement } from "@/components/LinSight/skill/SkillManagement";
import { canManageWorkbenchConfig } from "@/pages/ModelPage/manage/permissions";
import { canConfigureBuiltinTool } from './builtinConfigPolicy';

const MANAGED_TOOLS = [
    '天眼查',
    'Firecrawl', 'Jina AI', 'SiliconFlow',
    '发送邮件', '飞书消息', '联网搜索', '代码执行器', '经济金融数据'
];
// Newer built-in tools are matched by a child tool_key instead of the stored type name.
export const MANAGED_TOOL_KEYS = ['web_fetch', 'image_generation', 'dalle_image_generator'];

export const hasManagedToolKey = (children?: { tool_key?: string }[]) =>
    (children || []).some((child) => MANAGED_TOOL_KEYS.includes(child.tool_key || ''));

interface TabToolsProps {
    select?: any;
    onSelect: (tool: any) => void;
}

const TabTools = ({ select = null, onSelect }: TabToolsProps) => {
    const [keyword, setKeyword] = useState("");
    const [allData, setAllData] = useState([]);
    const { t } = useTranslation()

    const { user } = useContext(userContext)
    const { config: dshConfig } = useDshBrowserConfig()
    const queryClient = useQueryClient()
    const showToolPricing = select === null && !!(dshConfig?.credit_billing_enabled ?? dshConfig?.enabled)
    const canEditToolPricing = showToolPricing && canManageWorkbenchConfig(user)
    const [priceTarget, setPriceTarget] = useState<PricedToolChild | null>(null)
    const toolPricingQueryKey = ['dsh-tool-pricing', user?.user_id] as const
    const { data: toolPricing } = useQuery({
        queryKey: toolPricingQueryKey,
        queryFn: ({ signal }) => getToolPricingApi(null, signal),
        enabled: showToolPricing,
        retry: false,
        cacheTime: 0,
        staleTime: 0,
        refetchOnWindowFocus: false,
    })

    const [type, setType] = useState("");
    const editRef = useRef(null);
    const mcpDialogRef = useRef(null);

    useToolType(setType)
    const [loading, setLoading] = useState(true)

    // Permission management state
    const [permDialogOpen, setPermDialogOpen] = useState(false);
    const [permTarget, setPermTarget] = useState<{ id: string; name: string; systemPreset: boolean } | null>(null);
    const isBuiltinTool = type === "";
    const {
        actions: lazyActions,
        errors: lazyActionErrors,
        loading: lazyActionLoading,
        load: loadToolActions,
    } = useLazyResourceActions('tool', ['edit', 'delete', 'manage_permission'], true);

    const editScopeKey = JSON.stringify([user?.user_id, user?.leaf_tenant_id, managementRequestScope(), type]);
    const editScope = useRef<string | null>(editScopeKey);
    editScope.current = editScopeKey;
    const editRequest = useRef(0);
    useEffect(() => () => { editRequest.current += 1; }, [editScopeKey]);
    const openEditor = handleUiRequest(async (id: number | string, canDelete: boolean) => {
        const requestId = ++editRequest.current;
        const detail = await getToolEditDetailApi(id);
        if (editScope.current !== editScopeKey || requestId !== editRequest.current) return;
        const target = { ...detail, delete: canDelete };
        if (isBuiltinTool) toolsetRef.current.edit(target);
        else if (type === 'mcp') mcpDialogRef.current.open(target);
        else editRef.current.edit(target);
    });

    const requestId = useRef(0)
    const loadData = useCallback(async (kind = "custom") => {
        const id = ++requestId.current
        try {
            const tools = await getToolsApi(kind, { action: 'visible' })
            if (id !== requestId.current) return
            setAllData(tools)
            void queryClient.invalidateQueries({ queryKey: ['dsh-tool-pricing'] })
        } catch (error) {
            if (id === requestId.current) showApiError(error)
        } finally {
            if (id === requestId.current) setLoading(false)
        }
    }, [queryClient])
    useLayoutEffect(() => {
        if (type === 'skill') { setLoading(false); return; }
        setAllData([])
        setLoading(true)
        void loadData(type === 'mcp' ? 'mcp' : type === '' ? 'default' : 'custom')
        return () => { requestId.current += 1 }
    }, [type, loadData])

    const options = useMemo(() => {
        return allData.filter((el) => {
            // Search in tool name, description, API name, and API description
            const targetStr = `${el.name}-${el.description}-${el.children?.map((el) => {
                // For MCP, search includes parameter names and descriptions
                const param = type === 'mcp' ? (el.api_params.map((param) => param.name + param.description).join("-") || '') : ''
                return el.name + el.desc + param
            }).join("-") || ''}`
            return targetStr.toLowerCase().includes(keyword.trim().toLowerCase());
        });
    }, [allData, keyword, type]);

    const renderToolMenu = (tool: { id: string | number; name: string; is_preset?: number; children?: { id?: number; tool_key?: string }[] }) => {
        const id = String(tool.id);
        const groupKey = toolGroupKey(tool);
        const actions = lazyActions[id] ?? [];
        const canEdit = isBuiltinTool
            ? canConfigureBuiltinTool(actions) && (MANAGED_TOOLS.includes(tool.name) || hasManagedToolKey(tool.children))
            : actions.includes('edit');
        const canManage = actions.includes('manage_permission');
        const loadActions = () => { void loadToolActions(id); };
        return (
            <Dropdown align="end" onOpenChange={(open) => { if (open) loadActions(); }} menu={
                lazyActionLoading[id] ? (
                    <DropdownItem disabled>{t('knowledgeRowActions.loading', { ns: 'permission' })}</DropdownItem>
                ) : lazyActionErrors[id] ? (
                    <DropdownItem onSelect={loadActions}>
                        {t('error.checkFailed', { ns: 'permission' })}
                    </DropdownItem>
                ) : (
                    <>
                        {canEdit && (
                            <DropdownItem data-testid={`tool-group-edit-${groupKey}`} onSelect={() => void openEditor(tool.id, !isBuiltinTool && actions.includes('delete'))}>
                                {t('edit', { ns: 'bs' })}
                            </DropdownItem>
                        )}
                        {canManage && (
                            <DropdownItem onSelect={() => {
                                setPermTarget({ id, name: tool.name, systemPreset: tool.is_preset === 1 });
                                setPermDialogOpen(true);
                            }}>
                                {t('managePermission', { ns: 'permission' })}
                            </DropdownItem>
                        )}
                        {!canEdit && !canManage && (
                            <DropdownItem disabled>{t('knowledgeRowActions.empty', { ns: 'permission' })}</DropdownItem>
                        )}
                    </>
                )
            }>
                <Button color="default" variant="text" iconOnly data-testid={`tool-group-menu-${groupKey}`} aria-label={`${t('more', { ns: 'bs' })} ${tool.name}`}>
                    <Outlined.More />
                </Button>
            </Dropdown>
        );
    };

    const toolsetRef = useRef(null)
    const { loading: btnLoading, refresh } = useMcpRefrensh(t)

    // Usage mode (how end users meet each tool group) is managed on this page only,
    // never in the assistant's tool picker (select !== null).
    const showUsage = select === null
    const isManager = canManageWorkbenchConfig(user)
    const { data: usageModesMigrating } = useQuery({
        queryKey: ['tool-usage-modes-migrating', user?.user_id],
        queryFn: getUsageModesMigratingApi,
        enabled: showUsage && isManager,
        retry: false,
        refetchOnWindowFocus: false,
    })
    const [savingUsage, setSavingUsage] = useState<Set<string>>(new Set())
    const patchUsageRow = (id, changes) => setAllData((rows) => rows.map((row) => (
        String(row.id) === String(id) ? { ...row, ...changes } : row
    )))
    const handleUsageChange = async (tool, usage: ToolUsage) => {
        const id = String(tool.id)
        if (savingUsage.has(id)) return
        const previous = { usage_mode: tool.usage_mode, default_checked: tool.default_checked, auto_enabled: tool.auto_enabled }
        setSavingUsage((prev) => new Set(prev).add(id))
        patchUsageRow(id, { usage_mode: usage })
        try {
            const result = await setToolUsageModeApi(tool.id, usage)
            patchUsageRow(id, {
                usage_mode: result?.usage_mode ?? usage,
                default_checked: result?.default_checked,
                auto_enabled: result?.auto_enabled,
            })
            toast.show({ type: 'success', message: String(t('capabilityUsage.saved', { mode: t(`capabilityUsage.${result?.usage_mode ?? usage}`) })) })
        } catch (error) {
            patchUsageRow(id, previous)
            showApiError(error)
        } finally {
            setSavingUsage((prev) => {
                const next = new Set(prev)
                next.delete(id)
                return next
            })
        }
    }
    const renderUsage = (el) => {
        const saving = savingUsage.has(String(el.id))
        const editable = el.usage_mode_editable === true
        const name = type ? el.name : t(`categories.${el.name}.name`, { ns: 'tool', defaultValue: el.name })
        return (
            <div aria-busy={saving || undefined}>
                <ToolUsageSelect
                    value={el.usage_mode ?? toolUsageOf(el)}
                    toolName={name}
                    readOnly={!editable || saving}
                    reason={editable ? undefined : t(isManager ? 'capabilityUsage.readOnlyShared' : 'capabilityUsage.readOnlyNoPermission')}
                    onChange={(usage) => handleUsageChange(el, usage)}
                />
            </div>
        )
    }

    return (
        <div className="flex h-full relative">
            <div className="relative flex h-full w-full overflow-hidden bg-background-main-content">
                <div className="flex w-[17rem] shrink-0 flex-col overflow-y-auto border-r border-border-base p-6">
                    {type !== 'skill' && <SearchInput
                        className="shrink-0"
                        placeholder={t("tools.search")}
                        value={keyword}
                        onChange={(e) => setKeyword(e.target.value)}
                    />}
                    <div className="mt-4 shrink-0">
                        <div
                            className={`flex cursor-pointer items-center gap-2 rounded-md px-4 py-2 transition-all duration-200 hover:bg-muted-foreground/10 ${type === "" && "bg-muted-foreground/10"
                                }`}
                            onClick={() => setType("")}
                            data-testid="tool-category-builtin"
                        >
                            <Outlined.PeopleRound />
                            <span>{t("tools.builtinTools")}</span>
                        </div>
                        <div
                            className={`mt-1 flex cursor-pointer items-center gap-2 rounded-md px-4 py-2 transition-all duration-200 hover:bg-muted-foreground/10 ${type === "edit" && "bg-muted-foreground/10"
                                }`}
                            onClick={() => setType("edit")}
                        >
                            <Star />
                            <span>{t("tools.customTools")}</span>
                        </div>
                        <div
                            className={`mt-1 flex cursor-pointer items-center gap-2 rounded-md px-4 py-2 transition-all duration-200 hover:bg-muted-foreground/10 ${type === "mcp" && "bg-muted-foreground/10"
                                }`}
                            onClick={() => setType("mcp")}
                        >
                            <CpuIcon />
                            <span>{t("tools.mcpTools")}</span>
                        </div>
                        {select === null && canManageWorkbenchConfig(user) && <button
                            type="button"
                            className={`mt-1 flex w-full items-center gap-2 rounded-md px-4 py-2 text-left transition-colors hover:bg-muted-foreground/10 ${type === 'skill' ? 'bg-muted-foreground/10' : ''}`}
                            onClick={() => setType('skill')}
                        ><Sparkles /><span>{t('tools.skills')}</span></button>}
                    </div>
                    {type !== 'skill' && (
                        <p className="mt-auto shrink-0 break-words pt-6 text-sm text-muted-foreground">
                            {t("tools.manageCustomTools")}
                        </p>
                    )}
                </div>
                <div className="relative h-full min-w-0 flex-1 overflow-auto p-5 pb-20 pt-2 scrollbar-hide">
                    {type === 'skill' ? <SkillManagement /> : <>
                    {showUsage && usageModesMigrating && (
                        <div className="mt-4"><Alert type="warning" description={String(t('capabilityUsage.migrating'))} /></div>
                    )}
                    <div className="mb-4">
                        {type === 'edit' && <Button id="create-apitool" className="mt-4" onClick={() => editRef.current.open()}>
                            {t('create')}{t("tools.createCustomTool")}
                        </Button>}
                        {type === 'mcp' && <Button id="create-mcptool" className="mt-4" onClick={() => mcpDialogRef.current.open()}>
                            {t("tools.addMcpServer")}
                        </Button>}
                        {type === 'mcp' && <Button variant="outlined" disabled={btnLoading} className="mt-4 ml-4" onClick={async () => {
                                await refresh()
                                loadData("mcp")
                            }} color="default" loading={btnLoading}>

                            {t("tools.refresh")}
                        </Button>}
                    </div>
                    {
                        loading ? (
                            <SkeletonGroup label={t('bench.loading')}>
                                {Array.from({ length: 5 }, (_, index) => (
                                    <div key={index} className="flex items-center gap-2 border-b border-border-base py-4">
                                        <Skeleton width={32} height={32} radius={8} />
                                        <div className="flex flex-1 flex-col gap-2">
                                            <Skeleton width="20%" height={14} />
                                            <Skeleton width="50%" />
                                        </div>
                                    </div>
                                ))}
                            </SkeletonGroup>
                        ) : <Accordion type="single" collapsible className="w-full" data-testid="tool-list">
                            {showUsage && options.length > 0 && (
                                <div className="flex justify-end pr-4 pb-1 text-xs text-muted-foreground">
                                    <Tooltip content={<ToolUsageHelp kind="tool" />} contentClassName="max-w-[340px]">
                                        <span className="w-[128px] cursor-help">
                                            <span className="border-b border-dashed border-current">{t('capabilityUsage.title')}</span>
                                        </span>
                                    </Tooltip>
                                </div>
                            )}
                            {options.length ? (
                                options.map((el) => (
                                    <ToolItem
                                        key={el.id}
                                        type={type}
                                        select={select}
                                        data={el}
                                        onSelect={onSelect}
                                        rowMenu={select === null ? renderToolMenu(el) : null}
                                        showPricing={showToolPricing}
                                        pricingMap={toolPricing?.items ?? null}
                                        onSetPrice={canEditToolPricing ? setPriceTarget : null}
                                        headerAction={showUsage ? renderUsage(el) : null}
                                    ></ToolItem>
                                ))
                            ) : (
                                <div className="mt-2 pt-40 text-center text-sm text-muted-foreground">
                                    {t("tools.empty")}
                                </div>
                            )}
                        </Accordion>
                    }
                    </>}
                </div>
            </div>

            <EditTool
                onReload={() => {
                    setType('edit');
                    type === 'edit' && loadData();
                }}
                ref={editRef}
            />

            <McpServerDialog
                ref={mcpDialogRef}
                existingNames={options.map((el) => el.name)}
                onReload={() => loadData("mcp")}
                onSuccess={() => { }}
            />

            <ToolSet ref={toolsetRef} onChange={() => { void loadData("default"); }} />

            <ToolPriceDialog
                tool={priceTarget}
                item={priceTarget ? toolPricing?.items?.[String(priceTarget.id)] ?? null : null}
                creditSetting={toolPricing?.credit_setting ?? null}
                onClose={() => setPriceTarget(null)}
                onSaved={() => void queryClient.invalidateQueries({ queryKey: toolPricingQueryKey })}
                onConflict={() => void queryClient.invalidateQueries({ queryKey: toolPricingQueryKey })}
            />

            {/* Permission management dialog */}
            {permTarget && (
                <PermissionDialog
                    open={permDialogOpen}
                    onOpenChange={setPermDialogOpen}
                    allowAllMembers={permTarget.systemPreset}
                    systemPreset={permTarget.systemPreset}
                    resourceType="tool"
                    resourceId={permTarget.id}
                    resourceName={permTarget.name}
                />
            )}
        </div>
    );
}

export const useMcpRefrensh = () => {
    const [loading, setLoading] = useState(false);

    const { t } = useTranslation('tool')

    return {
        loading,
        async refresh() {
            setLoading(true);
            try {
            const res = await refreshMcpApi()
            if (res.length) {
                setLoading(false);
                return notification.open({ type: "error", description: (res.map(e => typeof e === "string" ? `${e} ${t("toolFetchFailed")}` : `${e.name}：${t(`api_errors:${e.code}`)}`)).filter(Boolean).join('\n') })
            }
            toast.show({ type: "success", message: String(t("refreshSuccess") ?? '') })
            } catch (error) {
                showApiError(error);
            } finally {
                setLoading(false);
            }
        }
    }
}

const useToolType = (setType) => {
    const [searchParams, setSearchParams] = useSearchParams();
    useEffect(() => {
        const type = searchParams.get('c');
        if (!type) return
        setSearchParams({})

        if (type === 'skill') { setType('skill'); return; }
        setType(type === 'mcp' ? type : 'edit')
        setTimeout(() => {
            document.getElementById(type === 'mcp' ? 'create-mcptool' : 'create-apitool')?.click()
        }, 100)
    }, [searchParams, setSearchParams, setType])
}

export default TabTools;
