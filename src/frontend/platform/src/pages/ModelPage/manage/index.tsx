// @ts-strict-ignore
import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { toast } from '@bisheng/ui';
import { Outlined } from "bisheng-icons";

import { Button } from "@bisheng/ui"
import { userContext } from "@/contexts/userContext"
import { useContext, useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
// import { transformModule, transformEvent, transformObjectType } from "../LogPage/utils"


import { changeLLmServerStatus, getAssistantModelList, getModelListApi, verifyLLmModelStatus } from "@/controllers/API/finetune"
import { useQuery } from "@tanstack/react-query"
import { useKnowledgePageScope } from "@/hooks/useKnowledgePageScope"
import { managementRequestScope } from "@/controllers/managementScope"
import { showApiError } from '@/controllers/request'
import { useNavigate, useSearchParams } from "react-router-dom"
import ModelConfig from "./ModelConfig"
import { canManageModelSettings } from "./permissions"
import { isSpeechModelType } from "./speechConfig"
import { ModelProviderRow } from "./ModelProviderRow"
import SystemModelConfig from "./SystemModelConfig"

// Saving a provider returns before its model probes finish: they run in the
// background, each bounded by the backend's 30s probe timeout. The list polls
// for a bounded window so the rows that the save reset to unknown pick up the
// verdict without a manual refresh.
const PROBE_POLL_MS = 3000
const PROBE_WINDOW_MS = 45000
const STATUS_UNKNOWN = 2

export default function Management() {
    const { scopes, isLoading } = useKnowledgePageScope();
    const scope = scopes?.ordinary;
    if (!scope) return isLoading ? <LoadingState size="page" /> : null;
    return <ManagementContent key={`${scope.identityKey}:${scope.tenantId}:${scope.managementTenantId}`} />;
}

function ManagementContent() {
    const { t, i18n } = useTranslation();
    useEffect(() => {
        i18n.loadNamespaces('model');
    }, [i18n]);

    const [data, setData] = useState([])
    const { user } = useContext(userContext)
    const [modelId, setModelId] = useState(null)
    const [systemModel, setSystemModel] = useState(false)
    const [systemModelTab, setSystemModelTab] = useState<string | undefined>(undefined)
    const [loading, setLoading] = useState(true)
    const { refetch } = useModel()
    const canManage = canManageModelSettings(user)
    const [searchParams, setSearchParams] = useSearchParams()
    const navigate = useNavigate()
    useEffect(() => {
        if (!canManage) return
        const tab = searchParams.get('systemModel')
        if (tab === 'dsh') {
            navigate('/dsh', { replace: true })
            return
        }
        // Wait for model list to load before opening SystemModelConfig — otherwise
        // AssisModel's ModelSelect sees empty options and nulls out existing model_ids.
        if (tab) {
            setSystemModelTab(tab)
            setSystemModel(true)
            const next = new URLSearchParams(searchParams)
            next.delete('systemModel')
            setSearchParams(next, { replace: true })
        }
    }, [searchParams, setSearchParams, data, navigate, canManage])

    const reload = async () => {
        setLoading(true)
        try {
            setData(await getModelListApi())
            await refetch()
        } catch (error) {
            showApiError(error)
        } finally {
            setLoading(false)
        }
    }
    useEffect(() => { reload() }, [])

    // 0 = not polling; otherwise the time after which polling gives up.
    const [probeUntil, setProbeUntil] = useState(0)
    useEffect(() => {
        if (!probeUntil) return
        const timer = setInterval(async () => {
            const list = await getModelListApi()
            setData(list)
            const pending = list.some(server => server.models.some(m => m.status === STATUS_UNKNOWN))
            if (!pending || Date.now() > probeUntil) setProbeUntil(0)
        }, PROBE_POLL_MS)
        return () => clearInterval(timer)
    }, [probeUntil])

    const handleGetRepeatName = (name) => {
        let index = 0
        let nameIndex = ''
        data.forEach(el => {
            if (el.name.indexOf(name) === 0) {
                const match = el.name.match(/\d+$/)
                const num = match ? match[0] : 0
                index = Math.max(index, Number(num))
                nameIndex = ` ${index + 1}`
            }
        })
        return `${name}${nameIndex}`
    }


    // off & online
    const handleCheck = async (serverId: number, modelId: number, online: boolean) => {
        await changeLLmServerStatus(String(modelId), Number(online));
        setData(prev => prev.map(server => server.id === serverId
            ? { ...server, models: server.models.map(model => model.id === modelId ? { ...model, online } : model) }
            : server));
        void refetch();
        return true;
    }

    const handleVerify = async (serverId: number, modelId: number) => {
        const result = await verifyLLmModelStatus(modelId);
        if (result?.id) {
            handleVerified(serverId, result);
            toast.show({ type: 'success', message: String(t('model.statusUpdated') ?? '') });
        }
    }

    // Patch the verified row from the response rather than refetching the whole
    // list — a refetch would collapse nothing but does throw away the expanded
    // state's scroll position for a single-row change.
    const handleVerified = (serverId, model) => {
        setData(prev => prev.map(server => server.id === serverId
            ? {
                ...server,
                models: server.models.map(el => el.id === model.id
                    ? { ...el, status: model.status, remark: model.remark, status_update_time: model.status_update_time }
                    : el)
            }
            : server))
    }

    if (modelId && canManage) return <ModelConfig
        id={modelId}
        onGetName={handleGetRepeatName}
        onBack={() => setModelId(null)}
        onReload={reload}
        onBerforSave={(id, name) => data.some(el => el.name === name && el.id !== id)}
        onAfterSave={(msg) => {
            toast.show({ type: 'success', message: String(msg ?? '') })
            reload()
            setProbeUntil(Date.now() + PROBE_WINDOW_MS)
        }}
    />

    if (systemModel && canManage) return <SystemModelConfig
        data={data}
        defaultTab={systemModelTab}
        onTabChange={setSystemModelTab}
        onBack={() => { setSystemModel(false); setSystemModelTab(undefined); }}
    />

    return <div className="relative bg-background-login h-full px-2 py-4">
        <div className="h-full overflow-y-auto">
            {/* v2.5.1 F019: scope switcher lives here (LLM is the only page
                whose data actually changes with scope). System-level config
                stays super-admin only regardless of active scope. */}
            <div className="ml-4 mr-2 flex items-center justify-between gap-4">
                <div>
                </div>
                <div className="flex gap-4">
                    {canManage && <Button onClick={() => setSystemModel(true)} variant="filled" data-testid="model-system-settings"
                        className="gap-1" color="default">
                        <Outlined.Setting />
                        {t('model.systemModelSettings')}
                    </Button>}
                    {canManage && <Button onClick={() => setModelId(-1)}>{t('model.addModel')}</Button>}
                    <Button variant="solid" color="default" loading={loading && data.length > 0} onClick={reload}>{t('model.refresh')}</Button>
                </div>
            </div>
            <div className="h-[85%]">
                <div className="flex h-10 justify-between items-center font-medium text-muted-foreground text-sm">
                    <span className="ml-4">{t('model.serviceProvider')}</span>
                    <span className="mr-5">{t('model.actions')}</span>
                </div>
                <div className="pb-20">
                    {loading && !data.length && (
                        <SkeletonGroup label={t('bench.loading')} className="mx-2">
                            {Array.from({ length: 5 }, (_, index) => (
                                <div key={index} className="mt-1 flex h-[52px] items-center gap-3 px-4">
                                    <Skeleton width={16} height={16} />
                                    <Skeleton width={28} height={28} radius={6} />
                                    <Skeleton width="18%" height={14} />
                                </div>
                            ))}
                        </SkeletonGroup>
                    )}
                    {
                        data.map(d => <ModelProviderRow
                            key={d.id}
                            canManage={canManage}
                            data={d}
                            probing={probeUntil > 0}
                            onToggle={(modelId, online) => handleCheck(d.id, modelId, online)}
                            onVerify={modelId => handleVerify(d.id, modelId)}
                            onModel={setModelId}
                        />)
                    }
                </div>
            </div>
        </div>
    </div>

}

// model list（embeddings llm）
export function useModel(type = 'llm') {
    const { scopes } = useKnowledgePageScope();
    const scope = scopes?.ordinary;
    const pin = managementRequestScope();
    const { data, isLoading, refetch, error } = useQuery({
        queryKey: [type === 'llm' ? "QueryModelsKey" : "QueryAssistantModelsKey", scope?.identityKey, scope?.tenantId, scope?.managementTenantId, pin],
        enabled: !!scope,
        cacheTime: 0,
        queryFn: async () => {
            if (managementRequestScope() !== pin) throw new Error('management_scope_changed');
            const result = await (type === 'llm' ? getModelListApi() : getAssistantModelList());
            if (managementRequestScope() !== pin) throw new Error('management_scope_changed');
            return result;
        },
        select: (data) => {
            const llmOptions = []
            const embeddings = []
            const asrModel = []
            const ttsModel = []
            const rerank = []
            data.forEach(server => {
                const serverEmbItem = { value: server.id, label: server.name, children: [] }
                const serverLlmItem = { value: server.id, label: server.name, children: [] }
                const serverAsrItem = { value: server.id, label: server.name, children: [] }
                const serverTtsItem = { value: server.id, label: server.name, children: [] }
                const rerankItem = { value: server.id, label: server.name, children: [] }
                server.models.forEach(model => {
                    const item = {
                        value: String(model.id),
                        label: model.model_name
                    }
                    if (!model.online) return
                    if (isSpeechModelType(model.model_type)) {
                        serverAsrItem.children.push(item)
                    } else if (model.model_type === 'tts') {
                        serverTtsItem.children.push(item)
                    } else if (model.model_type === 'embedding') {
                        serverEmbItem.children.push(item)
                    } else if (model.model_type === 'llm') {
                        serverLlmItem.children.push(item)
                    } else {
                        rerankItem.children.push(item)
                    }
                })

                if (serverLlmItem.children.length) llmOptions.push(serverLlmItem)
                if (serverEmbItem.children.length) embeddings.push(serverEmbItem)
                if (serverAsrItem.children.length) asrModel.push(serverAsrItem)
                if (serverTtsItem.children.length) ttsModel.push(serverTtsItem)
                if (rerankItem.children.length) rerank.push(rerankItem)
            });

            return { llmOptions, embeddings, asrModel, ttsModel, rerank }
        }
    });

    const {
        llmOptions = [],
        embeddings = [],
        asrModel = [],
        ttsModel = [],
        rerank = []
    } = (scope ? data : undefined) ?? {};
    return {
        llmOptions,
        embeddings,
        asrModel,
        ttsModel,
        isLoading,
        error,
        rerank,
        refetch
    }
}
