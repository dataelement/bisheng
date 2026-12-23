import { messagesForTransport } from '@bisheng/chat/core';
import { useRuntimeContext } from '@bisheng/chat';
import { createAssistantRuntimeContext, touchAssistantRuntimeContext, closeAssistantRuntimeContext, uploadAssistantRuntimeFile, type RuntimeFile } from '@/controllers/API/assistantRuntime';
import { showApiError } from '@/controllers/request';
import { isApiError } from '@bisheng/api-client';
// @ts-strict-ignore
import AppAvator from "@/components/bs-comp/cardComponent/avatar";
import ChatComponent from "@/components/bs-comp/chatComponent";
import { useMessageStore } from "@/components/bs-comp/chatComponent/messageStore";
import { useAssistantStore } from "@/store/assistantStore";
import { Button, Tag, toast } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

export default function TestChat({ assisId, guideQuestion, onClear, outdated = false, online = false, onApply = undefined as (() => void) | undefined }) {
    const token = localStorage.getItem("ws_token") || '';
    const wsUrl = `${location.host}${__APP_ENV__.BASE_URL}/api/v1/assistant/chat/${assisId}?t=${token}`

    const { messages, changeChatId, inputLocked } = useMessageStore()
    const { assistantState } = useAssistantStore()
    const { t } = useTranslation()
    const [files, setFiles] = useState<RuntimeFile[]>([]);
    const [uploading, setUploading] = useState(false);
    const picker = useRef<HTMLInputElement>(null);
    const getContext = useRuntimeContext({ identity: String(assisId), debug: true,
        api: { create: () => createAssistantRuntimeContext({ assistant_id: String(assisId), debug: true }), heartbeat: touchAssistantRuntimeContext, close: closeAssistantRuntimeContext }, onError: showApiError });
    const handleUpload = async (selected: FileList | null) => {
        if (!selected?.length || uploading) return;
        setUploading(true);
        try {
            const context = await getContext();
            for (const file of Array.from(selected)) {
                try { const uploaded = await uploadAssistantRuntimeFile(context.context_id, file); setFiles(previous => [...previous, uploaded]); }
                catch (error) {
                    if (isApiError(error) && error.httpStatus === 413) {
                        toast.show({ type: 'error', message: t('api_errors:assistantAttachmentTooLarge') });
                    } else {
                        showApiError(error);
                    }
                }
            }
        } catch (error) { showApiError(error); }
        finally { setUploading(false); if (picker.current) picker.current.value = ''; }
    };

    // Generate unique ID for edit page
    // const chatIdRef = useRef(generateUUID(32))
    useEffect(() => {
        // Establish websocket
        changeChatId('')
    }, [])

    // Get parameters before sending to send via websocket
    const getWsParamData = async (action, msg, data) => {
        const context = await getContext();
        const inputKey = 'input';
        const msgData = {
            chatHistory: messagesForTransport(messages),
            flow_id: data?.id || assisId,
            chat_id: '',
            name: assistantState.name,
            description: assistantState.desc,
            inputs: {}
        } as any
        if (msg) msgData.inputs = { [inputKey]: msg }
        msgData.inputs.context_id = context.context_id;
        msgData.inputs.files = files;
        if (data) msgData.inputs.data = data
        if (action === 'continue') msgData.action = action
        return [msgData, inputKey]
    }

    // The composer talks to the saved configuration, so reaching for the text box saves first.
    // Its other controls (stop, attach, send) keep their own meaning. An online assistant cannot be saved.
    const canApply = outdated && !online && !inputLocked;
    const composerGuard = canApply ? {
        onPointerDownCapture: (event) => {
            if (!(event.target instanceof HTMLTextAreaElement)) return;
            event.preventDefault();
            onApply?.();
        },
        onFocusCapture: (event) => { if (event.target instanceof HTMLTextAreaElement) onApply?.(); },
    } : undefined;

    return <div className="flex h-full flex-col">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-border-base px-4">
            <h2 className="text-body font-medium text-text-1">{t('build.debugPreview')}</h2>
            <Button className="ml-auto" size="small" variant="text" color="default" disabled={inputLocked} onClick={onClear}>
                <Outlined.Delete />
                {t('build.clearDebugConversation')}
            </Button>
        </div>
        <div className="min-h-0 flex-1 px-4 [&_#message-panne]:pt-6"><ChatComponent
            composerGuard={composerGuard}
            composerAppearance={{ root: 'bg-bg-page' }}
            composerNotice={outdated && <div data-composer-notice role="status" className="mb-2 flex min-h-10 items-center gap-3 rounded-xl bg-blue-50 py-2 pl-4 pr-3">
                <span className="min-w-0 flex-1 text-body text-text-1">{t(online ? 'build.onlineNotSavable' : 'build.previewOutdated')}</span>
                {!online && <Button size="small" variant="link" className="shrink-0" disabled={inputLocked} onClick={onApply}>{t('build.saveAndRestart')}</Button>}
            </div>}
            intro={<div className="mb-6 px-4">
                <AppAvator id={assistantState.name} url={assistantState.viewLogo || assistantState.logo} flowType={5} className="size-12 rounded-xl [&>svg]:size-7"></AppAvator>
                <p className="mt-4 break-words text-h3 font-medium text-text-1">{assistantState.name}</p>
                <p className="mt-1 line-clamp-3 break-words text-body text-text-2">{assistantState.desc || t('build.previewHint')}</p>
            </div>}
            chat={assistantState}
            debug
            logo={<AppAvator id={assistantState.name} url={assistantState.viewLogo || assistantState.logo} flowType={5} className=""></AppAvator>}
            questions={guideQuestion}
            useName=''
            guideWord=''
            wsUrl={wsUrl}
            onBeforSend={getWsParamData}
            onClickClear={onClear}
            composerAttachments={{ busy: uploading, hasAttachments: files.length > 0, onAttach: () => picker.current?.click(), onSent: () => setFiles([]), view: <div className="flex flex-wrap gap-2">
                <input ref={picker} type="file" multiple className="hidden" aria-label={t('assistantRuntime.upload')} accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.md,.html,.wps,.dps,.et,.png,.jpg,.jpeg,.webp,.gif,.bmp" onChange={event => void handleUpload(event.target.files)} />
                {files.map(file => <Tag key={file.file_id} closable onClose={() => setFiles(previous => previous.filter(item => item.file_id !== file.file_id))}>{file.file_name}</Tag>)}
            </div> }}
        ></ChatComponent></div>
    </div>
};
