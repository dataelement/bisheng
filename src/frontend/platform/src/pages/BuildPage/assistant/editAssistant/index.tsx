// @ts-strict-ignore
import { MessageStoreProvider as AssistantMessageStoreProvider } from '@/components/bs-comp/chatComponent/messageStore';
import { Button, toast } from '@bisheng/ui';
import ApiMainPage from "@/components/bs-comp/apiComponent";
import { useMessageStore } from "@/components/bs-comp/chatComponent/messageStore";
import { hasResourceAction, useResourceActions } from "@/components/bs-comp/permission/useResourceActions";

import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";

import { changeAssistantStatusApi, getAssistantDetailApi, saveAssistanttApi } from "@/controllers/API/assistant";
import { checkAppEditPermission } from "@/controllers/API/flow";
import { handleUiRequest, showApiError } from "@/controllers/request";
import { useAssistantStore } from "@/store/assistantStore";
import { OnlineState } from "@/types/flow";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { useBlocker, useNavigate, useParams } from "react-router-dom";
import Header from "./Header";
import Prompt from "./Prompt";
import Setting, { type InvalidSetting } from "./Setting";
import TestChat from "./TestChat";
import { useAutoDescription } from "./useAutoDescription";

function EditAssistantContent() {
    const { t } = useTranslation()
    const { id: assisId } = useParams()
    const navigate = useNavigate()
    const { state } = useLocation();
    const loca = state?.flow; // Get the passed flow data

    // assistant data
    const { assistantState, changed, setAssistantDetail, changeStatus, saveAfter, destroy } = useAssistantStore()
    const { startNewRound, insetSystemMsg, insetBsMsg, destory, setShowGuideQuestion } = useMessageStore()
    const [checking, setChecking] = useState(true)
    const [loadedAssistantId, setLoadedAssistantId] = useState('')
    const activeAssistant = useRef(assisId);
    activeAssistant.current = assisId;
    const assistantId = assisId ? String(assisId) : ''
    const { actions } = useResourceActions('assistant', assistantId ? [assistantId] : [], ['edit'])
    const canEdit = assistantId ? hasResourceAction(actions, assistantId, 'edit') : false
    // Read once on mount: Prompt clears this flag after it opens the optimization dialog
    const isNewRef = useRef(Boolean(window.assistantCreate))
    useAutoDescription(isNewRef.current && canEdit && !checking)

    const flowInit = async () => {
        await checkAppEditPermission(assisId, 5)

        await getAssistantDetailApi(assisId, 'v1').then((res) => {
            if (activeAssistant.current !== assisId) return
            setAssistantDetail(res)
            setLoadedAssistantId(String(assisId))
            setChecking(false)
            setShowGuideQuestion(true)
            setGuideQuestion(res.guide_question?.filter((item) => item) || [])
            res.guide_word && insetBsMsg(res.guide_word)
        })
    }

    useEffect(() => {
        setChecking(true)
        void flowInit().catch(showApiError).finally(() => { if (activeAssistant.current === assisId) setChecking(false) })
    }, [assisId])

    // Store displayed guide words independently
    const [guideQuestion, setGuideQuestion] = useState([])
    // Bumped after an applied save: the remounted chat opens a runtime context on the new configuration.
    const [chatRound, setChatRound] = useState(0)
    const applying = useRef(false)
    const restore = useRef<{ draft?: string; focus: boolean } | null>(null)
    const [invalidSettings, setInvalidSettings] = useState<InvalidSetting[]>([])
    const startRound = () => {
        destory()
        startNewRound(t('build.configurationUpdated'))
        setGuideQuestion(assistantState.guide_question.filter((item) => item))
        assistantState.guide_word && insetBsMsg(assistantState.guide_word)
    }
    // Save first: a rejected save must leave the conversation, and the unsaved state, as they were.
    const handleApply = async () => {
        if (applying.current) return
        applying.current = true
        const origin = document.activeElement as HTMLElement | null
        try {
            if (!await handleSave(true)) return
        } finally { applying.current = false }
        const composer = () => document.getElementById('bs-send-input') as HTMLTextAreaElement | null
        const draft = composer()?.value
        const movedOn = ![origin, composer(), document.body].includes(document.activeElement as HTMLElement)
        restore.current = { draft, focus: !movedOn }
        startRound()
        setChatRound(round => round + 1)
    }
    // The remount drops the caret and the draft; the caret returns only if the user did not move on.
    useEffect(() => {
        const input = document.getElementById('bs-send-input') as HTMLTextAreaElement | null
        if (!restore.current || !input) return
        const { draft, focus } = restore.current
        restore.current = null
        if (draft) input.value = draft
        if (focus) input.focus()
    }, [chatRound])
    const handleClearChat = () => {
        if (handleCheck()) startRound()
    }


    // Save assistant details
    const handleSave = async (showMessage = false) => {
        if (!canEdit) return false
        if (!handleCheck()) return false
        const payload = {
            ...assistantState,
            skill_ids: (assistantState.skill_bindings ?? []).map(item => item.skill_id),
            flow_list: assistantState.flow_list.map(item => item.id),
            tool_list: assistantState.tool_list.map(item => item.id),
            knowledge_list: assistantState.knowledge_list.map(item => item.id),
            guide_question: assistantState.guide_question.filter((item) => item),
            logo: assistantState.viewLogo ? assistantState.logo : '',
        }
        delete payload.knowledge_ids
        delete payload.reference_states
        delete payload.skill_bindings
        const result = await saveAssistanttApi(payload)
        if (!result) return false
        const refreshed = await getAssistantDetailApi(assistantState.id, 'v1')
        if (activeAssistant.current !== assisId || useAssistantStore.getState().assistantState !== assistantState) return false
        setAssistantDetail(refreshed)
        showMessage && toast.show({ type: 'success', message: t('skills.saveSuccessful') })
        saveAfter()
        return true
    }

    // Publish assistant online
    const handleOnline = async (online) => {
        if (!handleCheck()) return
        if (online) {
            if (!await handleSave()) return
            await changeAssistantStatusApi(assistantState.id, 2).then(() => {
                toast.show({ type: 'success', message: t('skills.onlineSuccessful') })
            })
            setTimeout(() => {
                navigate('/build')
            }, 1200);
        } else {
            await changeAssistantStatusApi(assistantState.id, 1).then(() => {
                changeStatus(1)
            })
        }
    }

    // Validate assistant data
    const handleCheck = () => {
        const errors = []
        const invalid: InvalidSetting[] = []
        if (
            assistantState.max_token === undefined ||
            !Number.isInteger(assistantState.max_token) ||
            assistantState.max_token < 0 ||
            assistantState.max_token > 100 * 10000
        ) {
            errors.push(t('skills.chatHistoryMaxToken'));
            invalid.push('parameters')
        }
        if (!assistantState.model_name) {
            errors.push(t('build.modelRequired'))
            invalid.push('model')
        }
        if (assistantState.guide_question.some(que => que.length > 50)) {
            errors.push(t('skills.guideQuestions50'))
            invalid.push('opening')
        }
        if (assistantState.guide_word.length > 1000) {
            errors.push(t('skills.promptWords1000'))
            invalid.push('opening')
        }

        setInvalidSettings(invalid)
        if (errors.length) {
            toast.show({ type: 'error', message: errors.join('\n') })
            return false
        }
        return true
    }

    // Cleanup
    useEffect(() => {
        return () => { activeAssistant.current = undefined; destroy(); }
    }, [])

    const [showApiPage, setShowApiPage] = useState(false)
    // Save on leave
    const blocker = useBeforeUnload(changed, checking)
    const handleSaveAndClose = async () => {
        if (!canEdit) return blocker.reset?.()
        if (await handleSave(true)) blocker.proceed?.()
    }

    if (checking || loadedAssistantId !== assistantId) return null

    return <div className="flex h-[calc(100vh-var(--license-banner-h,0px))] flex-col bg-bg-page">
        <Header loca={loca} canEdit={canEdit} changed={changed} onSave={handleUiRequest(() => handleSave(true))} onLine={handleUiRequest(handleOnline)} onTabChange={(t) => setShowApiPage(t === 'api')}></Header>
        <div className={`flex min-h-0 flex-1 ${showApiPage ? 'hidden' : ''}`}>
            {/* Three equal columns; the settings stop growing at 640px. Editing surface: one page, split by a hairline. Narrow windows stack it and scroll it as a whole. */}
            <div className="flex min-w-0 flex-1 flex-col overflow-y-auto min-[1200px]:flex-row min-[1200px]:overflow-hidden">
                <Prompt canEdit={canEdit}></Prompt>
                <div className="shrink-0 border-border-base px-6 pb-6 pt-[26px] max-[1199px]:border-t min-[1200px]:min-w-[400px] min-[1200px]:max-w-[640px] min-[1200px]:flex-1 min-[1200px]:overflow-y-auto min-[1200px]:border-l">
                    <Setting invalid={invalidSettings}></Setting>
                </div>
            </div>
            {/* Trying surface: set apart from the editing one by its gray ground. */}
            <div className="w-1/3 min-w-[400px] shrink-0 bg-fill-2 p-3">
                <div className="relative h-full overflow-hidden rounded-2xl border border-border-base bg-bg-page">
                    <TestChat key={chatRound} guideQuestion={guideQuestion} assisId={assisId} outdated={changed && canEdit}
                        online={assistantState.status === OnlineState.OnLine} onApply={handleUiRequest(handleApply)} onClear={handleClearChat}></TestChat>
                </div>
            </div>
        </div>
        <div className={`min-h-0 flex-1 ${showApiPage ? '' : 'hidden'}`}>
            <ApiMainPage />
        </div>
        <Dialog open={blocker.state === "blocked"}>
            <DialogContent className="sm:max-w-[425px]" close={false}>
                <DialogHeader>
                    <DialogTitle>{t('prompt')}</DialogTitle>
                    <DialogDescription>{assistantState.status === OnlineState.OnLine ? t('build.assistantOnlineNoEdit') : t('build.unsavedChangesLeave')}</DialogDescription>
                </DialogHeader>
                <DialogFooter>
                    {
                        assistantState.status !== OnlineState.OnLine && <Button className="leave" onClick={handleUiRequest(handleSaveAndClose)}>
                            {t('build.leaveAndSave')}
                        </Button>
                    }
                    <Button variant="solid" onClick={() => blocker.proceed?.()} color="danger">
                        {t('build.leaveWithoutSave')}
                    </Button>
                    <Button variant="outlined" onClick={() => {
                        blocker.reset?.()
                    }} color="default">
                        {t('cancel')}
                    </Button>
                </DialogFooter>
            </DialogContent>
        </Dialog>
    </div>
};


// Save prompt when leaving page
const useBeforeUnload = (changed, checking) => {
    const { t } = useTranslation()

    // Prompt to save when leaving. Only with unsaved changes: the browser dialog
    // otherwise shows on every reload or back step that leaves the page.
    useEffect(() => {
        if (checking || !changed) return
        const fun = (e) => {
            const confirmationMessage = `${t('flow.unsavedChangesConfirmation')}`;
            (e || window.event).returnValue = confirmationMessage; // Compatible with different browsers
            return confirmationMessage;
        }
        window.addEventListener('beforeunload', fun);
        return () => { window.removeEventListener('beforeunload', fun) }
    }, [checking, changed])

    return useBlocker(changed);
}

export default function EditAssistant() {
    return <AssistantMessageStoreProvider><EditAssistantContent /></AssistantMessageStoreProvider>;
}
