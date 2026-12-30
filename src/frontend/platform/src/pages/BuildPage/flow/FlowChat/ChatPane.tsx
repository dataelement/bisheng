// @ts-strict-ignore
import { MessageStoreProvider as WorkflowMessageStoreProvider } from './messageStore';
import type { ComponentProps } from 'react';
import { TabsContext } from "@/contexts/tabsContext";
import type { FlowVersionItem } from "@/types/flow";
import AppAvator from "@/components/bs-comp/cardComponent/avatar";
import { useContext,useEffect,useMemo } from "react";
import Chat from "./Chat";
import { useMessageStore } from "./messageStore";
import { useAssistantDebugContexts } from '../hooks/useAssistantDebugContexts';
import { Button } from '@bisheng/ui';
import { useTranslation } from 'react-i18next';

interface ChatPaneProps {
    debug?: boolean;
    autoRun?: boolean;
    chatId: string;
    flow: any;
    wsUrl?: string;
    version?: FlowVersionItem;
}

function ChatPaneContent({ debug = false, autoRun = false, chatId, flow, wsUrl = '',version }: ChatPaneProps) {
    const { changeChatId } = useMessageStore()
    const { version: selectedVersion } = useContext(TabsContext)
    const { t } = useTranslation();
    const debugContexts = useAssistantDebugContexts(flow, chatId);
    const executionHints = {
        execution_mode: chatId.startsWith('test') ? 'preview' : 'saved',
        version_id: (version ?? selectedVersion)?.id,
        ...(chatId.startsWith('test') ? { assistant_context_ids: debugContexts.contexts, mcp_chat_id: chatId } : {}),
    }

    useEffect(() => {
        changeChatId(chatId)
    }, [chatId])

    const getMessage = (action, { nodeId, msg, category, extra, files, source, message_id }) => {
        if (action === 'refresh_flow') {
            // return getFlowApi(flow.id, 'v1').then(f => {
            const { data, ...other } = flow
            const { edges, nodes, viewport } = other
            return {
                action: 'init_data',
                ...executionHints,
                chat_id: chatId.startsWith('test') ? undefined : chatId,
                flow_id: flow.id,
                data: {
                    ...other,
                    edges,
                    nodes,
                    viewport
                }
            }
            // })
        }
        if (action === 'flowInfo') {
            return {
                flow_id: flow.id,
                chat_id: chatId.startsWith('test') ? undefined : chatId,
            }
        }
        if (action === 'getInputForm') {
            const node = flow.nodes.find(node => node.id === nodeId)
            if (node.data.tab.value === 'input') return null
            let form = null
            node.data.group_params.some(group => group.params.some(param => {
                if (param.tab === 'form') {
                    form = param
                    return true
                }
                return false
            }))
            return form
        }
        if (action === 'input') {
            const node = flow.nodes.find(node => node.id === nodeId)
            const tab = node.data.tab.value
            let variable = ''
            node.data.group_params.some(group =>
                group.params.some(param => {
                    if (param.tab === tab) {
                        variable = param.key
                        return true
                    }
                    return false
                })
            )
            return {
                action,
                flow_id: flow.id,
                chat_id: chatId.startsWith('test') ? undefined : chatId,
                data: {
                    [nodeId]: {
                        data: {
                            [variable]: msg,
                            dialog_files_content: files
                        },
                        message: msg,
                        message_id,
                        category,
                        extra,
                        source
                    }
                }
            }
        }

        return {
            action,
            ...(action === 'init_data' ? executionHints : {}),
            chat_id: chatId.startsWith('test') ? undefined : chatId,
            flow_id: flow.id,
            data: flow
        }
    }

    const logo = useMemo(() => {
        return <AppAvator id={flow.name} url={flow.logo} flowType={flow.flow_type} className=""></AppAvator>
    }, [flow])

    if (debugContexts.error) return <Button onClick={debugContexts.retry}>{t('flow:retryModelLoad')}</Button>;
    if (debugContexts.loading) return <p className="text-body-sm text-text-3">{t('sharedUi.selectLoading')}</p>;
    return <Chat
        title={flow.name}
        debug={debug}
        autoRun={autoRun}
        useName=''
        guideWord=''
        logo={logo}
        clear
        wsUrl={wsUrl}
        onBeforSend={getMessage}
        version = {version}
    ></Chat>

};

export default function ChatPane(props: ComponentProps<typeof ChatPaneContent>) {
    return <WorkflowMessageStoreProvider><ChatPaneContent {...props} /></WorkflowMessageStoreProvider>;
}
