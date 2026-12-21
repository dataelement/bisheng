// @ts-strict-ignore
import { useEffect, useMemo, useState, useRef } from "react";
import { useRecoilState, useRecoilValue } from "recoil";
import { ConversationComposer, useRuntimeContext, type RuntimeContextReceipt } from '@bisheng/chat';
import { ASSISTANT_FILE_ACCEPT, createAssistantRuntimeContext, uploadAssistantRuntimeFile } from '~/api/assistantRuntime';
import { showApiError } from '~/api/request';
import { Outlined } from "bisheng-icons";
import SpeechToTextComponent from "~/components/Voice/SpeechToText";
import { useRecordingAudioLoading } from "~/components/Voice/textToSpeechStore";
import { useVoiceModels } from "~/hooks/useVoice";
import { useLocalize } from "~/hooks";
import { useOptionalStandaloneChatContext } from "~/pages/standaloneChat/StandaloneChatContext";
import InputFiles from "./components/InputFiles";
import { bishengConfState, currentRunningState } from "./store/atoms";
import { useAreaText } from "./useAreaText";
import DragDropOverlay from "~/components/Chat/Input/Files/DragDropOverlay";
import { useFileDropAndPaste } from "./useFileDropAndPaste";
import "~/components/Chat/chat-surface.css";

const composerAppearance = {
    root: "app-chat-composer",
    panel: "dsh-chat-composer",
    toolbar: "dsh-composer-toolbar",
    field: "dsh-composer-writing",
    editor: "dsh-composer-editor",
    hint: "text-caption text-text-3",
    rows: 1,
    attachButton: "dsh-composer-add",
    sendButton: "dsh-composer-submit dsh-composer-send",
    stopButton: "dsh-composer-submit",
    attachIcon: <Outlined.Plus size={14} aria-hidden />,
    sendIcon: <Outlined.ArrowUp size={18} aria-hidden />,
};

export default function ChatInput({ readOnly, v }) {
    const standaloneChat = useOptionalStandaloneChatContext();
    const [bishengConfig] = useRecoilState(bishengConfState);
    const { inputDisabled, error: inputMsg, showUpload, showStop, showReRun } = useRecoilValue(currentRunningState);
    // useAreaText
    const contextGetter = useRef<(() => Promise<RuntimeContextReceipt>) | null>(null);
    const { accepts, inputRef, setChatFiles, handleRestart, handleSendClick, handleStopClick, chatState, chatId, preparingSend } = useAreaText(async () => contextGetter.current?.());
    const assistant = Number(chatState?.flow?.flow_type) === 5;
    const getContext = useRuntimeContext({ identity: `${chatState?.flow?.id}:${chatId}`, debug: false,
        api: {
            create: () => chatState?.flow?.runtime_context && Date.parse(chatState.flow.runtime_context.expires_at) > Date.now() + 15000 ? Promise.resolve(chatState.flow.runtime_context) : createAssistantRuntimeContext(chatState.flow.id, v, chatId || undefined),
            heartbeat: () => Promise.resolve(), close: () => Promise.resolve(),
        }, onError: showApiError });
    contextGetter.current = getContext;
    const handleAssistantUpload = async (file: File, signal?: AbortSignal) => {
        const context = await getContext();
        const uploaded = await uploadAssistantRuntimeFile(chatState.flow.id, v, context, file, signal);
        return { ...uploaded, filepath: uploaded.file_url, context_id: context.context_id };
    };

    const [fileUploading, setFileUploading] = useState(false);
    const [fileCount, setFileCount] = useState(0);
    const [audioOpening] = useRecordingAudioLoading();
    const localize = useLocalize();
    const { data: modelData } = useVoiceModels();
    const showVoice = modelData?.asr_model?.id;

    const inputFilesRef = useRef(null);

    // handle drop and paste
    const { isDragging, handlePaste } = useFileDropAndPaste({
        enabled: showUpload && !readOnly && !inputDisabled,
        onFilesReceived: (files) => {
            inputFilesRef.current?.upload(files);
        }
    });

    const placeholder = useMemo(() => {
        return inputDisabled ?
            (inputMsg.code ? localize(`api_errors.${inputMsg.code}`, { ...(inputMsg.data || {}), defaultValue: localize('api_errors.fallback') }) : ' ')
            : localize('com_ui_please_enter_question')
    }, [inputDisabled, inputMsg, localize]);

    useEffect(() => {
        inputDisabled && setTimeout(() => {
            inputRef.current?.focus()
        }, 60)
    }, [inputDisabled]);

    return <ConversationComposer appearance={standaloneChat ? undefined : composerAppearance}
        inputRef={inputRef} canExecute={!readOnly} inputDisabled={inputDisabled}
        busy={fileUploading || audioOpening || preparingSend} hasAttachments={fileCount > 0} showStop={showStop}
        showRestart={showReRun && !inputMsg.code && !showStop}
        labels={{ attach: localize('shared:app_chat.attach'), send: localize('shared:app_chat.send'), stop: localize('com_ui_stop'), restart: localize('com_ui_restart') }}
        placeholder={placeholder} hint={bishengConfig?.dialog_tips}
        onSend={() => { void handleSendClick().then(sent => { if (sent) setFileCount(0); }); }} onStop={handleStopClick} onRestart={handleRestart}
        onAttach={showUpload ? () => inputFilesRef.current?.openPicker() : undefined} attachmentDisabled={audioOpening}
        onPaste={handlePaste} overlay={isDragging ? <DragDropOverlay /> : undefined}
        voice={showVoice ? <SpeechToTextComponent disabled={inputDisabled || readOnly || showStop} onChange={text => {
            if (inputRef.current) { inputRef.current.value += text; inputRef.current.dispatchEvent(new Event('input', { bubbles: true })); }
        }} /> : undefined}
        attachments={showUpload ? <InputFiles key={assistant ? `${chatState.flow.id}:${chatId}` : undefined}
            hideTrigger ref={inputFilesRef} v={v} showVoice={showVoice} accepts={assistant ? ASSISTANT_FILE_ACCEPT : accepts}
            uploadFile={assistant ? handleAssistantUpload : undefined}
            disabled={readOnly || audioOpening || inputDisabled} size={bishengConfig?.uploaded_files_maximum_size || (assistant ? 50 : 200)}
            onChange={files => {
                if (files === null) { setFileUploading(true); return; }
                setFileUploading(false); setFileCount(files.length); setChatFiles(files);
            }} /> : undefined} />;
}
