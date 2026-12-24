// @ts-strict-ignore
import { useEffect, useRef, useState } from "react";
import { useRecoilState, useRecoilValue } from "recoil";
import { FLOW_TYPES } from ".";
import { SkillMethod } from "./appUtils/skillMethod";
import { chatFileState, chatIdState, currentChatState, runningState, submitDataState, tabsState, bishengConfState } from "./store/atoms";
import { ActionType } from "./useWebsocket";
import { fileAcceptToInputAccept, normalizeFileAccept } from "./fileAcceptUtils";
import { showApiError } from '~/api/request';
import type { RuntimeContextReceipt } from '@bisheng/chat';

const eventTarget = new EventTarget();
const AREA_TEXT_EVENT = 'AREA_TEXT_EVENT'

export const enum EVENT_TYPE {
    FILE_ACCEPTS = 'file_accepts',
    RETRY = 'retry',
    FORM_SUBMIT = 'form_submit',
    MESSAGE_INPUT = 'message_input',
    INPUT_SUBMIT = 'input_submit',
    STOP = 'stop',
    RE_ENTER = 're_enter'
}

export const FileTypes = {
    ALL: ['.PNG', '.JPEG', '.JPG', '.BMP', '.PDF', '.OFD', '.TXT', '.MD', '.HTML', '.XLS', '.XLSX', '.CSV', '.DOC', '.DOCX', '.PPT', '.PPTX'],
    IMAGE: ['.PNG', '.JPEG', '.JPG', '.BMP'],
    FILE: ['.PDF', '.OFD', '.TXT', '.MD', '.HTML', '.XLS', '.XLSX', '.CSV', '.DOC', '.DOCX', '.PPT', '.PPTX'],
    MEDIA: ['.MP3', '.WAV', '.M4A', '.AAC', '.FLAC', '.OGG', '.MP4', '.MOV', '.AVI', '.MKV', '.WEBM'],
}

export const useAreaText = (getAssistantContext?: () => Promise<RuntimeContextReceipt | undefined>) => {
    const textareaRef = useRef<HTMLTextAreaElement>(null)
    const [_, setSubmitDataState] = useRecoilState(submitDataState)
    const [__, setRunningState] = useRecoilState(runningState)
    const [chatFile, setChatFileState] = useRecoilState(chatFileState)
    const chatState = useRecoilValue(currentChatState)
    const [chatId] = useRecoilState(chatIdState)
    const [tabs] = useRecoilState(tabsState)
    const bishengConfig = useRecoilValue(bishengConfState)

    const [accepts, setAccepts] = useState('')
    const [preparingSend, setPreparingSend] = useState(false);
    const preparingRef = useRef(false);
    const contextGetter = useRef(getAssistantContext);
    contextGetter.current = getAssistantContext;
    const activeChat = useRef(chatId);
    activeChat.current = chatId;

    const handleInput = () => {
        const textarea = textareaRef.current
        if (textarea) {
            textarea.style.height = 'auto'
            textarea.style.height = textarea.scrollHeight + 'px'
        }
    }

    // 发送输入(引导词)
    const handleSendClick = async (msg = '') => {
        if (preparingRef.current) return false;
        if (!msg && textareaRef.current?.value.trim() === "" && chatFile.length === 0) return
        const message = msg || textareaRef.current?.value || ""
        let context: RuntimeContextReceipt | undefined;
        if (chatState.flow.flow_type === FLOW_TYPES.ASSISTANT && contextGetter.current) {
            preparingRef.current = true;
            setPreparingSend(true);
            try { context = await contextGetter.current(); }
            catch (error) { showApiError(error); return false; }
            finally { preparingRef.current = false; setPreparingSend(false); }
            if (activeChat.current !== chatId) return false;
        }

        if (chatState.flow.flow_type === FLOW_TYPES.WORK_FLOW) {
            setSubmitDataState({
                input: message,
                action: ActionType.INPUT,
                chatId,
                flow: chatState!.flow,
                files: chatFile,
            })
        } else {
            const data = SkillMethod.getSendParam({ tabs, flow: chatState.flow, chatId, message })
            if (chatState.flow.flow_type === FLOW_TYPES.ASSISTANT) {
                data.inputs.files = chatFile.map(file => ({ ...file, file_url: file.file_url ?? file.filepath, file_name: file.file_name ?? file.name }));
                data.inputs.context_id = context?.context_id ?? chatFile[0]?.context_id;
            }
            setSubmitDataState({
                input: message,
                action: ActionType.SKILL_INPUT,
                data,
                files: data.inputs.files,
            })
        }
        if (textareaRef.current) {
            textareaRef.current.value = ""
            handleInput() // 重置高度
        }

        // running
        setRunningState((prev) => ({
            ...prev,
            [chatId]: {
                ...prev[chatId],
                running: true,
                showStop: true,
                showUpload: false,
                inputDisabled: true,
                guideWord: undefined,
            },
        }))
        setChatFileState([])
        return true;
    }
    const sendLatest = useRef(handleSendClick);
    sendLatest.current = handleSendClick;

    const handleStopClick = () => {
        setSubmitDataState({
            action: ActionType.STOP
        })
        setRunningState((prev) => ({
            ...prev,
            [chatId]: {
                ...prev[chatId],
                running: false,
                showStop: false,
            },
        }))
    }

    // 表单输入
    const handleFormSubmit = ({ message, nodeId, data, skill }: { message: string; nodeId: string; data: any, skill?: boolean }) => {
        if (skill) {
            const _data = SkillMethod.getSendParam({ tabs, flow: chatState.flow, chatId, message })
            _data.inputs.data = data;

            setSubmitDataState({
                input: message,
                action: ActionType.SKILL_FORM_SUBMIT,
                data: _data
            })
        } else {
            setSubmitDataState({
                input: message,
                action: ActionType.FORM_SUBMIT,
                data,
                nodeId,
                chatId,
                flowId: chatState.flow.id,
            })
        }

        setRunningState((prev) => ({
            ...prev,
            [chatId]: {
                ...prev[chatId],
                running: true,
                showStop: true,
                showUpload: false,
                inputDisabled: true,
                inputForm: false,
            },
        }))
    }

    // 重新运行
    const handleRestart = () => {
        setSubmitDataState({
            action: ActionType.RESTART,
            chatId,
            flow: chatState.flow,
        })
        setRunningState((prev) => ({
            ...prev,
            [chatId]: {
                ...prev[chatId],
                running: true,
                showStop: true,
                showUpload: false,
                inputForm: false,
                showReRun: false,
            },
        }))
    }

    // 切换会话时，自动提交一次
    // useEffect(() => {
    //     setSubmitDataState({
    //         input: textareaRef.current?.value || "",
    //         chatId,
    //         flow: chatState.flow,
    //     })
    // }, [chatId])


    // 接收事件的处理
    useEffect(() => {
        const handleEvent = (event: CustomEvent) => {
            console.log('处理自定义事件:', event.detail);
            const action = event.detail.action;
            switch (action) {
                case EVENT_TYPE.FILE_ACCEPTS:
                    const { chatId: _chatId, fileAccept } = event.detail
                    const kinds = normalizeFileAccept(fileAccept, {
                        mediaEnabled: !!bishengConfig?.enable_media_upload,
                    })
                    const acceptStr = fileAcceptToInputAccept(kinds)
                    chatId === _chatId && setAccepts(acceptStr || '*')
                    break
                case EVENT_TYPE.FORM_SUBMIT:
                    handleFormSubmit(event.detail)
                    break;
                case EVENT_TYPE.MESSAGE_INPUT:
                    setSubmitDataState({
                        action: ActionType.MESSAGE_INPUT,
                        chatId,
                        flowId: chatState.flow.id,
                        data: event.detail.data
                    })
                    break;
                case EVENT_TYPE.INPUT_SUBMIT:
                    void sendLatest.current(event.detail.data)
                    break;
                case EVENT_TYPE.RE_ENTER:
                    if (event.detail.autoSend) {
                        void sendLatest.current(event.detail.text)
                    } else if (textareaRef.current) {
                        textareaRef.current.value = event.detail.text
                    }
                    break;
                // case EVENT_TYPE.RETRY:
                //     setSubmitDataState({
                //         input: '',
                //         action: ActionType.INIT_DATA,
                //         chatId,
                //         flow: chatState.flow,
                //         files: [],
                //     })
                //     break;
                // case EVENT_TYPE.STOP:
                //     setSubmitDataState({ action: ActionType.STOP })
                //     break;
                default:
                    // 处理其他事件
                    break;

            }
        };

        // 添加事件监听器
        eventTarget.addEventListener(AREA_TEXT_EVENT, handleEvent as EventListener);

        // 返回清理函数
        return () => {
            eventTarget.removeEventListener(AREA_TEXT_EVENT, handleEvent as EventListener);
        };
    }, [chatId]);


    return {
        inputRef: textareaRef,
        handleInput,
        handleSendClick,
        handleStopClick,
        handleRestart,
        setChatFiles: setChatFileState,
        accepts,
        chatState,
        chatId,
        preparingSend
    }
}


// 其他组件使用以下方法发送事件
export const emitAreaTextEvent = (data: any) => {
    const event = new CustomEvent(AREA_TEXT_EVENT, {
        detail: data,
    })
    eventTarget.dispatchEvent(event)
}
