// @ts-strict-ignore
import { Button } from '@bisheng/ui';
import { asRecord, displayText } from '@bisheng/chat/core';
import AppAvator from "@/components/bs-comp/cardComponent/avatar";
import MessagePanne from "@/components/bs-comp/chatComponent/MessagePanne";
import { MessageStoreProvider as AssistantMessageStoreProvider, useMessageStore } from "@/components/bs-comp/chatComponent/messageStore";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";

import { Tooltip } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { getDeleteFlowApi } from "@/controllers/API/flow";
import { showApiError } from "@/controllers/request";
import ChatMessages from "@/pages/BuildPage/flow/FlowChat/ChatMessages";
import { MessageStoreProvider as WorkflowMessageStoreProvider, useMessageStore as useFlowMessageStore } from "@/pages/BuildPage/flow/FlowChat/messageStore";
import { AppNumType } from "@/types/app";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";

function AppChatDetailContent() {
    const { fid, cid, type: typeStr } = useParams()
    const type = Number(typeStr)
    // console.log('fid, cid :>> ', fid, cid);
    const { t } = useTranslation()

    const loading = false;
    const title = t('log.detailedSession');
    const [appInfo, setAppInfo] = useState({ name: '', logo: '' })
    const { loadHistoryMsg, loadMoreHistoryMsg, changeChatId, clearMsgs } = useMessageStore()
    const {
        loadHistoryMsg: loadFlowHistoryMsg,
        loadMoreHistoryMsg: loadMoreFlowHistoryMsg,
        changeChatId: changeFlowChatId,
        clearMsgs: clearFlowMsgs } = useFlowMessageStore()

    useEffect(() => {
        let active = true
        // Audit history uses retained session metadata, independent of the live application.
        void getDeleteFlowApi(cid).then(detail => {
            if (!active) return
            const info = asRecord(detail)
            setAppInfo({ name: displayText(info.flow_name), logo: displayText(info.flow_logo) })
        }).catch(showApiError)

        type === AppNumType.FLOW ? loadFlowHistoryMsg(fid, cid, {
            appendHistory: true,
            lastMsg: ""
        }) : loadHistoryMsg(fid, cid, {
            appendHistory: true,
            lastMsg: ''
        })
        changeChatId(cid)
        changeFlowChatId(cid)
        return () => {
            active = false
            clearMsgs()
            clearFlowMsgs()
        }
    }, [fid, cid, type])

    const logo = <AppAvator id={appInfo.name || fid} flowType={type} url={appInfo.logo} className="size-5 min-w-5" />

    return <div className="relative h-full">
        {loading && <div className="absolute w-full h-full top-0 left-0 flex justify-center items-center z-10 bg-[rgba(255,255,255,0.6)] dark:bg-blur-shared">
            <LoadingState size="page" />
        </div>}
        <div className="flex h-full flex-col bg-background-login px-4">
            <div className="flex shrink-0 justify-between items-center py-4">
                <div className="flex items-center">
                    <Tooltip content={t('back')} side="top">
                        <Button size="medium" aria-label={t('back')} variant="outlined" onClick={() => window.history.back()} color="default" iconOnly><Outlined.ArrowLeft size={16} /></Button>
                    </Tooltip>
                    <span className=" text-gray-700 text-sm font-black pl-4">{title}</span>
                </div>
            </div>
            <div className="min-h-0 flex-1">
                {type === AppNumType.FLOW
                    ? <ChatMessages logo={logo} debug showFeedback useName={''} guideWord={''} loadMore={() => loadMoreFlowHistoryMsg(fid, true)} onMarkClick={null}></ChatMessages>
                    : <MessagePanne chat={appInfo} logo={logo} debug showFeedback useName='' guideWord=''
                        loadMore={() => loadMoreHistoryMsg(fid, true)}
                    ></MessagePanne>
                }
            </div>
        </div>
    </div >
};

export default function AppChatDetail() {
    const { fid, cid, type } = useParams();
    return <AssistantMessageStoreProvider key={`${fid}:${cid}:${type}`}><WorkflowMessageStoreProvider><AppChatDetailContent /></WorkflowMessageStoreProvider></AssistantMessageStoreProvider>;
}
