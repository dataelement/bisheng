import { McpPending } from '@bisheng/chat/mcp';
import { mcpActions } from '@/controllers/API/mcp';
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
import { Button, toast } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

type DebugFile = { id: number; file: File; uploaded?: RuntimeFile };

function ImagePreview({ file, label }: { file: File; label: string }) {
    const [url, setUrl] = useState<string>();
    useEffect(() => {
        const preview = URL.createObjectURL(file);
        setUrl(preview);
        return () => URL.revokeObjectURL(preview);
    }, [file]);
    return <img alt={label} src={url} className="size-10 rounded-md bg-fill-1 object-contain" />;
}

export default function TestChat({ assisId, guideQuestion, onClear, outdated = false, online = false, onApply = undefined as (() => void) | undefined }) {
    const token = localStorage.getItem("ws_token") || '';
    const wsUrl = `${location.host}${__APP_ENV__.BASE_URL}/api/v1/assistant/chat/${assisId}?t=${token}`

    const { messages, changeChatId, inputLocked } = useMessageStore()
    const { assistantState } = useAssistantStore()
    const { t } = useTranslation()
    const [files, setFiles] = useState<DebugFile[]>([]);
    const [uploading, setUploading] = useState(false);
    const sequence = useRef(0);
    const images = files.filter(item => item.uploaded && /\.(png|jpe?g|webp|gif|bmp)$/i.test(item.file.name));
    const blocked = uploading || files.some(item => !item.uploaded);
    const swap = (first: DebugFile, second: DebugFile) => {
        setFiles(current => current.map(item => item === first ? second : item === second ? first : item));
    };
    const [contextId, setContextId] = useState('');
    const picker = useRef<HTMLInputElement>(null);
    const getContext = useRuntimeContext({ identity: String(assisId), debug: true,
        api: { create: () => createAssistantRuntimeContext({ assistant_id: String(assisId), debug: true }), heartbeat: touchAssistantRuntimeContext, close: closeAssistantRuntimeContext }, onError: showApiError });
    const handleUpload = async (selected: FileList | null) => {
        if (!selected?.length || uploading) return;
        const batch = Array.from(selected);
        setUploading(true);
        try {
            const context = await getContext();
            for (const file of batch) {
                const id = ++sequence.current;
                try {
                    const uploaded = await uploadAssistantRuntimeFile(context.context_id, file);
                    setFiles(previous => [...previous, { id, file, uploaded }]);
                }
                catch (error) {
                    setFiles(previous => [...previous, { id, file }]);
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
        if (blocked) throw new Error(t('assistantRuntime.uploadFailed'));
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
        setContextId(context.context_id);
        msgData.inputs.context_id = context.context_id;
        msgData.inputs.files = files.map(item => item.uploaded);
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
        <div className="min-h-0 flex-1"><ChatComponent
            composerGuard={composerGuard}
            composerNotice={<>
                <McpPending chatId={contextId} active={inputLocked} actions={mcpActions} translate={t} />
                {outdated && <div data-composer-notice role="status" className="mb-2 flex min-h-10 items-center gap-3 rounded-xl bg-blue-50 py-2 pl-4 pr-3">
                <span className="min-w-0 flex-1 text-body text-text-1">{t(online ? 'build.onlineNotSavable' : 'build.previewOutdated')}</span>
                {!online && <Button size="small" variant="link" className="shrink-0" disabled={inputLocked} onClick={onApply}>{t('build.saveAndRestart')}</Button>}
            </div>}</>}
            intro={assistantState.desc || t('build.previewHint')}
            chat={assistantState}
            logo={<AppAvator id={assistantState.name} url={assistantState.viewLogo || assistantState.logo} flowType={5} className="size-9 min-w-9 rounded-md [&>svg]:size-6"></AppAvator>}
            questions={guideQuestion}
            wsUrl={wsUrl}
            onBeforSend={getWsParamData}
            composerAttachments={{ busy: blocked, hasAttachments: files.length > 0, onAttach: () => picker.current?.click(), onSent: () => setFiles([]), view: <div className="flex flex-wrap gap-2 px-3.5 empty:hidden">
                <input ref={picker} type="file" multiple className="hidden" aria-label={t('assistantRuntime.upload')} accept=".pdf,.doc,.docx,.ppt,.pptx,.xls,.xlsx,.txt,.md,.html,.wps,.dps,.et,.png,.jpg,.jpeg,.webp,.gif,.bmp" onChange={event => void handleUpload(event.target.files)} />
                {files.map(item => {
                    const index = images.indexOf(item);
                    const label = t('assistantRuntime.number', { number: index + 1 });
                    const name = item.file.name;
                    return <div key={item.id} className="flex max-w-full items-center gap-1 rounded-lg border border-border-base p-1 text-body-sm">
                        {index >= 0 && <ImagePreview file={item.file} label={label} />}
                        <span className="min-w-0 truncate" title={name}>{index >= 0 && label + ' · '}{name}</span>
                        {!item.uploaded && <span className="text-error" role="alert">{t('assistantRuntime.uploadFailed')}</span>}
                        {index >= 0 && images.length > 1 && [-1, 1].map(offset => <Button
                            key={offset} iconOnly size="small" variant="text" color="default"
                            aria-label={name + ' · ' + t(offset < 0 ? 'assistantRuntime.earlier' : 'assistantRuntime.later')}
                            disabled={inputLocked || uploading || !images[index + offset]} onClick={() => swap(item, images[index + offset])}>
                            {offset < 0 ? <Outlined.ArrowLeft /> : <Outlined.ArrowRight />}
                        </Button>)}
                        <Button iconOnly size="small" variant="text" color="default" aria-label={name + ' · ' + t('assistantRuntime.remove')}
                            disabled={inputLocked} onClick={() => setFiles(current => current.filter(other => item !== other))}>
                            <Outlined.Close />
                        </Button>
                    </div>;
                })}
                {!!images.length && <p className="w-full text-caption text-text-3">{t('assistantRuntime.notice')}</p>}
            </div> }}
        ></ChatComponent></div>
    </div>
};
