/**
 * Simplified chat input with configurable toolbar.
 * Features: file upload (InputFiles + drag/paste), voice input (STT),
 * model/knowledge/tools selectors, mutual exclusion for kb/tools/files.
 */
import {
    memo,
    useCallback,
    useEffect,
    useImperativeHandle,
    useLayoutEffect,
    useMemo,
    useRef,
    useState,
    type KeyboardEvent,
    type Ref,
} from "react";
import { useNavigate } from "react-router-dom";
import { useRecoilValue, useRecoilState } from "recoil";
import store from "~/store";
import { buildChatAccept, canProcessChatImage, isFileNameAccepted } from "~/common/chatAccept";
import { taskModeSkillsState } from "~/store/linsight";
import { useQuery } from '@tanstack/react-query';
import { createPortal } from 'react-dom';
import { RecommendedSkills } from './RecommendedSkills';
import { getSelectableSkills } from '~/api/linsight';
import { ChatSkillSelector } from "./Input/ChatSkillSelector";
import { ChatResourceMenu } from "~/components/Chat/Input/ChatResourceMenu";

import { ComposerEditor, readSentComposerReferences, type ComposerEditorActions } from "./Input/ComposerEditor";
import { ComposerSendIcon } from "./Input/ComposerSendIcon";
import type { SentComposerReference } from "./Input/composerReferences";
import { splitComposerKnowledge } from './Input/composerKnowledge';
import { useComposerReferences } from "./Input/useComposerReferences";
import { labelForGroup, type AvailableToolGroup } from "./Input/AgentToolSelector";
import { handleComposerResourceKeyDown } from "./Input/composerResourceKeyboard";
import { AttachmentBar } from "~/components/Chat/Input/AttachmentBar";
import DragDropOverlay from "~/components/Chat/Input/Files/DragDropOverlay";
import { Outlined } from "bisheng-icons";
import { ArrowDown, ShieldAlert } from "lucide-react";
import { Tooltip } from "@bisheng/ui";
import { Popover, PopoverContent, PopoverTrigger } from "~/components/ui/Popover";
import useMediaQuery from "~/hooks/useMediaQuery";
import { Button } from "~/components/ui";
import { useVoiceDraft } from "~/hooks/Input/useVoiceDraft";
import SpeechToTextComponent from "~/components/Voice/SpeechToText";
import { useContainerCompact, TOOLBAR_COMPACT_THRESHOLD } from "~/hooks";
import { useGetWorkbenchModelsQuery } from "~/hooks/queries/data-provider";
import useLocalize from "~/hooks/useLocalize";
import { useToastContext } from "~/Providers";
import InputFiles from "~/pages/appChat/components/InputFiles";
import { resolveUploadSizeLimits } from "~/pages/knowledge/knowledgeUtils";
import { useFileDropAndPaste } from "~/pages/appChat/useFileDropAndPaste";
import { bishengConfState } from "~/pages/appChat/store/atoms";
import { cn, removeFocusRings } from "~/utils";
import AiModelSelect from "./AiModelSelect";
import { DefaultModelNotice } from "./DefaultModelNotice";
import type { AttachmentAsk } from "./chatAskHandoff";
import type { ApplyChatWelcomeExample } from "./ChatWelcomeExamples";

export interface AiChatInputFeatures {
    modelSelect?: boolean;
    knowledgeBase?: boolean;
    tools?: boolean;
    fileUpload?: boolean;
    voiceInput?: boolean;
    /** F035 Track H: show the task-mode entry (daily chat surface only). */
    taskModeEntry?: boolean;
    /** This input uses the task-mode landing and its skill selections. */
    taskMode?: boolean;
}

/**
 * The subset of an attachment the leave-task-mode cleanup needs: a display name
 * (whichever of the four spellings this list happens to use) and an id to remove
 * it by. Kept structural so it fits both the committed `chatFiles` entries and
 * the in-flight `uploadingFiles` ones.
 */
interface DroppableAttachment {
    clientId?: string;
    id?: string;
    name?: string;
    file_name?: string;
    filename?: string;
}

interface AiChatInputProps {
    /** Identifies the composer across async admission checks and navigation. */
    composerIdentity?: string;
    size?: '' | 'mini';
    auditBelowInput?: boolean;
    /** False on an established conversation: only switches the placeholder to the follow-up wording. */
    allowConfiguration?: boolean;
    features?: AiChatInputFeatures;
    disabled?: boolean;
    isStreaming?: boolean;
    /** True while backend ASR is processing attached media after send. */
    isParsingMedia?: boolean;
    modelOptions?: any[];
    modelValue?: any;
    hasMessages?: boolean;
    /**
     * Landing-page only: render the soft drop shadow (Figma 12669:66966).
     * In-conversation inputs sit flush above the message list, so they keep
     * the border but drop the shadow.
     */
    elevated?: boolean;
    onModelChange?: (val: string) => void;
    /** Programmatic model-value repairs from AiModelSelect (not user picks). */
    onModelAutoChange?: (val: string) => void;
    /** New daily conversation: may show the one-time default-model upgrade notice beside the picker. */
    defaultModelNotice?: boolean;
    placeholder?: string;
    /** files: uploaded file list [{path, name}], null means still uploading */
    onSend: (text: string, files?: any[] | null, references?: SentComposerReference[]) => void | boolean | Promise<void | boolean>;
    onStop: () => void;
    onScrollToBottom: () => void;
    /** Optional controlled value — for filling in preset questions */
    value?: string;
    onChange?: (val: string) => void;
    /** Config for knowledge base and tools */
    bsConfig?: any;
    /** Knowledge base state */
    selectedOrgKbs?: any[];
    knowledgeAccessMessage?: string;
    onSelectedOrgKbsChange?: (val: any[]) => void;
    /** Support Lingsi mode UI differences */
    isLingsi?: boolean;
    /**
     * Landing page coordination: fires whenever the attachment bar's presence
     * changes (kb / file / skill mounted or cleared) so the parent can hide the
     * welcome subtitle while keeping the title + input box positions fixed.
     */
    onSelectionPresenceChange?: (hasSelection: boolean) => void;
    /**
     * Landing page only: a question handed over from a module page together with the
     * file it is about (see chatAskHandoff). The input uploads the file, fills in the
     * question and sends by itself once the file is uploaded and parsed.
     */
    attachmentAsk?: AttachmentAsk | null;
    /** The ask was sent, or could not be (upload unavailable / failed). */
    onAttachmentAskDone?: () => void;
    /**
     * F035: toggle task mode in place (no route jump). When provided, the
     * task-mode entry / toggle / skill-pick call this instead of navigating, so
     * the daily welcome page (/c) can own task mode as local state. When absent,
     * the legacy navigate fallback is used (the /linsight Sop usage relies on it).
     */
    onToggleTaskMode?: () => void;
    recommendationSlot?: HTMLDivElement | null;
    welcomeExampleRef?: Ref<ApplyChatWelcomeExample>;
}

function ChatRetentionHint({ label }: { label: string }) {
    const touch = useMediaQuery("(pointer: coarse), (hover: none)");
    const icon = <ShieldAlert aria-hidden="true" className="size-4" />;
    const classes = "dsh-chat-audit-indicator inline-flex shrink-0 items-center text-text-3";
    if (touch) {
        return (
            <Popover>
                <PopoverTrigger asChild>
                    <button type="button" aria-label={label} className={`${classes} relative btn-touch-hit justify-center size-8`}>
                        {icon}
                    </button>
                </PopoverTrigger>
                <PopoverContent side="top" collisionPadding={12} aria-label={label}
                    className="max-w-[calc(100vw-24px)] p-3 text-body-sm">
                    {label}
                </PopoverContent>
            </Popover>
        );
    }
    return (
        <Tooltip content={label}>
            <span role="img" tabIndex={0} aria-label={label} className={`${classes} cursor-help`}>
                {icon}
            </span>
        </Tooltip>
    );
}

const AiChatInput = memo(
    ({
        size = '',
        composerIdentity = '',
        auditBelowInput = false,
        allowConfiguration = true,
        features,
        disabled = false,
        isStreaming = false,
        isParsingMedia = false,
        modelOptions,
        modelValue,
        placeholder = '',
        hasMessages,
        elevated = false,
        onModelChange,
        onModelAutoChange,
        defaultModelNotice = false,
        onSend,
        onStop,
        onScrollToBottom,
        value: externalValue,
        onChange: onExternalChange,
        bsConfig,
        selectedOrgKbs = [],
        knowledgeAccessMessage,
        onSelectedOrgKbsChange,
        isLingsi = false,
        onSelectionPresenceChange,
        onToggleTaskMode,
        attachmentAsk,
        onAttachmentAskDone,
        recommendationSlot,
        welcomeExampleRef,
    }: AiChatInputProps) => {
        const localize = useLocalize();
        const { showToast } = useToastContext();
        const {
            modelSelect = true,
            knowledgeBase = true,
            tools = true,
            fileUpload = true,
            voiceInput = true,
            // Off by default: AiChatInput is reused by other surfaces (e.g.
            // Subscription AiAssistantPanel) that must not expose task mode.
            taskModeEntry = false,
            taskMode = false,
        } = features ?? {};

        // Upload size limit comes from /api/v1/env (Recoil bishengConfState),
        // not /api/v1/workstation/config. bsConfig does not carry this field,
        // so reading it from bsConfig would silently fall back to the default.
        const envConfig = useRecoilValue(bishengConfState);

        // F004: on the conversation page a run in progress accepts messages
        // (AC-12), so `isStreaming` does not block the composer. Only that page
        // passes a composer identity; the other surfaces that reuse this input
        // (subscription dock, /linsight) own a stream that takes one turn at a time.
        const runComposer = !isLingsi && !!composerIdentity;
        // Web and embedded Chat use the same stored conversations, independent of Work's model policy.
        const auditLabel = localize('runComposer.contentAudit');
        const blockedByRun = isStreaming && !runComposer;
        // F004: a message sent while a run is in progress carries text only, and
        // the run keeps its model. Uploading and the model selector wait for the
        // run to end; typing and sending stay available.
        const runLocked = runComposer && isStreaming;

        // Collapse toolbar labels to icons when the toolbar's own width (not the
        // viewport's) runs short — e.g. once the sidebar opens on a mid-size screen.
        const { ref: toolbarRef } = useContainerCompact(TOOLBAR_COMPACT_THRESHOLD);

        // Selected skills stay across sends, shared by the landing and conversation inputs.
        // Both daily chat and deep research mount them (F004 AC-45).
        const [dailySkills, setDailySkills] = useRecoilState(taskModeSkillsState('new'));
        // The layout's useSkillPreferences prunes and persists the selection; this
        // shares its cache to show recommended skills, including ones not yet turned on.
        const skillCatalog = useQuery({ queryKey: ['linsightSelectableSkills'], queryFn: getSelectableSkills,
            enabled: !isLingsi, refetchOnWindowFocus: false, staleTime: 0, retry: false });

        const [selectedTools, setSelectedTools] = useRecoilState(store.selectedAgentTools);

        // True while an IME composition is in flight — see handleKeyDown.
        const isComposingRef = useRef(false);
        const prevTaskModeRef = useRef(taskMode);

        const isControlled = externalValue !== undefined;
        const [internalText, setInternalText] = useState("");
        const text = isControlled ? externalValue : internalText;
        const setText = useCallback(
            (val: string) => {
                if (isControlled) {
                    onExternalChange?.(val);
                } else {
                    setInternalText(val);
                }
            },
            [isControlled, onExternalChange]
        );
        const textAreaRef = useRef<HTMLDivElement>(null);
        const editorActions = useRef<ComposerEditorActions>(null);
        const voice = useVoiceDraft(textAreaRef, text, setText);
        const [isTextareaScrollable, setIsTextareaScrollable] = useState(false);
        /** True only while user is actively scrolling — drives .scroll-on-scroll (see style.css). */
        const [isTextareaScrolling, setIsTextareaScrolling] = useState(false);
        const textareaScrollHideTimerRef = useRef<number | null>(null);

        const updateTextareaScrollable = useCallback(() => {
            const el = textAreaRef.current;
            setIsTextareaScrollable(el ? el.scrollHeight > el.clientHeight : false);
        }, []);

        const handleTextareaScroll = useCallback(() => {
            if (!isTextareaScrollable) return;
            setIsTextareaScrolling(true);
            if (textareaScrollHideTimerRef.current) {
                window.clearTimeout(textareaScrollHideTimerRef.current);
            }
            textareaScrollHideTimerRef.current = window.setTimeout(() => {
                setIsTextareaScrolling(false);
                textareaScrollHideTimerRef.current = null;
            }, 700);
        }, [isTextareaScrollable]);

        useLayoutEffect(() => {
            const id = requestAnimationFrame(() => updateTextareaScrollable());
            return () => cancelAnimationFrame(id);
        }, [text, updateTextareaScrollable]);

        useEffect(() => {
            if (!isTextareaScrollable) {
                setIsTextareaScrolling(false);
            }
        }, [isTextareaScrollable]);

        useEffect(() => {
            return () => {
                if (textareaScrollHideTimerRef.current) {
                    window.clearTimeout(textareaScrollHideTimerRef.current);
                }
            };
        }, []);

        // File upload state
        const [fileUploading, setFileUploading] = useState(false);
        const [chatFiles, setChatFiles] = useState<any[] | null>(null);
        const [uploadingFiles, setUploadingFiles] = useState<Array<{
            id: string;
            clientId?: string;
            name: string;
            previewUrl?: string;
            mediaPreviewUrl?: string;
            mediaCoverUrl?: string;
            cover_filepath?: string;
            mediaDurationSec?: number;
            /** Folder upload: path relative to the picked folder root. */
            relative_path?: string;
        }>>([]);
        const inputFilesRef = useRef<any>(null);
        const supportsVision = modelOptions?.some(
            (model) => String(model.id) === String(modelValue) && model.visual,
        ) ?? false;
        const supportsImageParsing = !!bsConfig?.enable_etl4lm;

        // Ordinary chat keeps the selected skills and the supported document attachments.
        // Fires only on a true→false transition, never on mount or re-entry.
        useEffect(() => {
            if (prevTaskModeRef.current && !taskMode) {
                const dailyAccept = buildChatAccept({
                    enableMedia: !!envConfig?.enable_media_upload,
                    includeOfd: !isLingsi,
                });
                const isKept = (name: string) => isFileNameAccepted(name || "", dailyAccept);
                const dropped: string[] = [];
                const collect = (f: DroppableAttachment) => {
                    const name = f?.name || f?.file_name || f?.filename || "";
                    if (isKept(name)) return true;
                    dropped.push(name);
                    // Drop it inside InputFiles too, otherwise its own list would keep
                    // re-publishing the file through onFilesStateChange.
                    inputFilesRef.current?.removeByClientId?.(f?.clientId ?? f?.id);
                    return false;
                };
                setChatFiles((prev) => (prev ? prev.filter(collect) : prev));
                setUploadingFiles((prev) => prev.filter(collect));
                if (dropped.length) {
                    showToast?.({
                        message: localize("com_task_mode_files_dropped", { 0: dropped.join("、") }),
                        status: "warning",
                    });
                }
            }
            prevTaskModeRef.current = taskMode;
            // Environment configuration is read when the mode transition fires; leaving it
            // out keeps a config refetch from re-running the cleanup.
            // eslint-disable-next-line react-hooks/exhaustive-deps
        }, [taskMode]);

        // Voice input: check if ASR model is available
        const { data: modelData } = useGetWorkbenchModelsQuery();
        const showVoice = voiceInput && !!modelData?.asr_model?.id;

        // Show file upload feature
        const showUpload = fileUpload && bsConfig?.fileUpload?.enabled;

        // F035 (v2.6): the 添加技能 entry is hidden until admin enables it in
        // 工作台-技能管理. Absent on legacy deployments → treated as disabled.
        const showAddSkill = true;

        // Daily chat always runs through the agent flow. Tools, knowledge bases
        // and files coexist freely — there is no mutex.
        // Skills work in daily chat and in deep research, so the picker does not
        // depend on the task-mode entry.
        const showSkillPicker = !isLingsi && !!onSelectedOrgKbsChange && showAddSkill;
        // Tools are sent with every request (see useAiChat), so an established
        // conversation keeps the picker: a tool removed from the composer can be
        // added back, and a later turn can use a tool the first one did not.
        // The entry stays without turned-on tools; the menu then says where to
        // turn them on (AC-27).
        const showToolPicker = !!tools && !isLingsi && !!onSelectedOrgKbsChange;
        const filesDisabled = !!disabled || runLocked;

        // Resource IDs share the native editor document while execution metadata stays in state.
        const mountedSkills = !isLingsi ? dailySkills : [];
        const showMountedTools = showToolPicker;
        const mountedTools = useMemo(
            () => (showMountedTools ? selectedTools : []),
            [showMountedTools, selectedTools],
        );
        // F005: configured knowledge bases the admin hid from the composer stay selected
        // without a tag. The editor rebuilds the list from its tags, so add them back.
        const { visible: composerKbs, hidden: hiddenKbs } = useMemo(
            () => splitComposerKnowledge(isLingsi ? [] : selectedOrgKbs, bsConfig?.orgKbs),
            [isLingsi, selectedOrgKbs, bsConfig?.orgKbs],
        );
        const handleComposerKbsChange = useMemo(
            () => onSelectedOrgKbsChange && ((items: typeof selectedOrgKbs) => onSelectedOrgKbsChange([...items, ...hiddenKbs])),
            [onSelectedOrgKbsChange, hiddenKbs],
        );
        const { references, onReferencesChange } = useComposerReferences(
            mountedSkills, composerKbs, setDailySkills, handleComposerKbsChange,
            mountedTools, setSelectedTools,
            (tool) => labelForGroup(
                (bsConfig?.tools as AvailableToolGroup[] | undefined)?.find(group => group.id === tool.id) ?? tool,
                localize,
            ),
        );

        const navigate = useNavigate();

        // Drag & paste file support (only when not disabled by exclusion)
        const { isDragging, handlePaste } = useFileDropAndPaste({
            // Stays on while a run locks uploads: the drop or paste is taken and
            // answered with the reason, instead of the browser opening the file.
            enabled: showUpload && !disabled,
            // Task mode only: a dropped directory is expanded with its tree
            // preserved. Daily chat has no workspace to rebuild a tree in.
            allowFolders: taskMode,
            onFilesReceived: (files: FileList | File[]) => {
                if (runLocked) {
                    showToast?.({ message: localize('runComposer.uploadLocked'), status: 'warning' });
                    return;
                }
                inputFilesRef.current?.upload(files);
            },
        });

        // Auto-focus when controlled value is set externally (e.g. preset question)
        useEffect(() => {
            if (isControlled && externalValue) {
                textAreaRef.current?.focus();
            }
        }, [externalValue, isControlled]);

        const filesParsing = (chatFiles ?? []).some(
            (file) => file?.parsing_status && !['completed', 'failed'].includes(file.parsing_status),
        );

        // Blocks a second send while an async onSend (e.g. the department lease
        // check) is still deciding; the draft is not cleared until it resolves.
        const composerIdentityRef = useRef(composerIdentity);
        composerIdentityRef.current = composerIdentity;
        const mountedRef = useRef(true);
        useEffect(() => {
            mountedRef.current = true;
            return () => { mountedRef.current = false; };
        }, []);
        const sendPendingRef = useRef<{ identity: string } | null>(null);
        const handleSend = useCallback(async () => {
            const trimmed = text.trim();
            // Workbench: uploaded files require accompanying text before send.
            if (!trimmed || disabled || blockedByRun || isParsingMedia || fileUploading || filesParsing) return;
            if (sendPendingRef.current?.identity === composerIdentity) return;
            if (!taskMode && !isLingsi && chatFiles?.some((file) => !canProcessChatImage(
                file.name || file.file_name || file.filename || '', supportsVision, supportsImageParsing,
            ))) {
                showToast?.({ message: localize('chatImage.processingRequired'), status: 'warning' });
                return;
            }
            // Pass files through to parent. The local first-frame poster is a blob
            // that this component revokes on the very next line, and it outranks
            // the server cover in the message bubble — so it stops here, and the
            // bubble goes back to `cover_filepath` once parsing produces it.
            const files = chatFiles?.map((file) => file?.mediaCoverUrl?.startsWith('blob:')
                ? { ...file, mediaCoverUrl: undefined }
                : file) ?? chatFiles;
            const sentReferences = textAreaRef.current ? readSentComposerReferences(textAreaRef.current, references) : [];
            const pending = { identity: composerIdentity };
            sendPendingRef.current = pending;
            let accepted: void | boolean;
            try {
                accepted = await (sentReferences.length ? onSend(trimmed, files, sentReferences) : onSend(trimmed, files));
            } finally {
                if (sendPendingRef.current === pending) sendPendingRef.current = null;
            }
            // A lease check may finish after another project draft was opened.
            // Its result must not clear the new draft's text or attachments.
            if (accepted === false || !mountedRef.current || composerIdentityRef.current !== pending.identity) return;
            setText("");
            setChatFiles(null);
            setUploadingFiles([]);
            inputFilesRef.current?.clear();
            // Reset textarea height
            if (textAreaRef.current) {
                textAreaRef.current.style.height = "auto";
            }
            setIsTextareaScrollable(false);
            setIsTextareaScrolling(false);
            if (textareaScrollHideTimerRef.current) {
                window.clearTimeout(textareaScrollHideTimerRef.current);
                textareaScrollHideTimerRef.current = null;
            }
        }, [text, disabled, blockedByRun, isParsingMedia, fileUploading, filesParsing, onSend, chatFiles, setText, taskMode, isLingsi, supportsVision, supportsImageParsing, showToast, localize, composerIdentity, references]);

        // ── Handed-over ask (chatAskHandoff): upload its file, then send unattended ──
        const startedAskKeyRef = useRef<string | null>(null);
        const deferredAskKeyRef = useRef<string | null>(null);
        const [autoSendAskKey, setAutoSendAskKey] = useState<string | null>(null);
        useEffect(() => {
            if (!attachmentAsk || startedAskKeyRef.current === attachmentAsk.key) return;
            if (deferredAskKeyRef.current !== attachmentAsk.key) setText(attachmentAsk.text);
            // InputFiles ignores uploads while disabled. Keep the file on this
            // draft until the composer can accept it, then require a manual send.
            if (filesDisabled) {
                deferredAskKeyRef.current = attachmentAsk.key;
                return;
            }
            startedAskKeyRef.current = attachmentAsk.key;
            if (!showUpload || !inputFilesRef.current?.upload) {
                // Uploads are switched off for this deployment: leave the question in the
                // box for the user to send rather than sending it stripped of its subject.
                onAttachmentAskDone?.();
                return;
            }
            inputFilesRef.current.upload([attachmentAsk.file]);
            if (attachmentAsk.manualOnly || deferredAskKeyRef.current === attachmentAsk.key) {
                onAttachmentAskDone?.();
                return;
            }
            setAutoSendAskKey(attachmentAsk.key);
        }, [attachmentAsk, filesDisabled, showUpload, setText, onAttachmentAskDone]);
        useEffect(() => {
            if (!autoSendAskKey || autoSendAskKey !== attachmentAsk?.key) return;
            // Parsing can outlive the selected model's availability. Never submit
            // an article unattended with a replacement model.
            const requested = attachmentAsk.modelId;
            if (requested != null && (String(modelValue) !== String(requested) ||
                !modelOptions?.some((model) => String(model.id) === String(requested)))) {
                setAutoSendAskKey(null);
                onAttachmentAskDone?.();
                showToast?.({ message: localize('com_knowledge.ask_model_unavailable'), status: 'warning' });
                return;
            }
            const ready = (chatFiles?.length ?? 0) > 0 && uploadingFiles.length === 0 && !fileUploading && !filesParsing;
            if (!ready || !text.trim()) return;
            setAutoSendAskKey(null);
            handleSend();
            onAttachmentAskDone?.();
        }, [autoSendAskKey, attachmentAsk, modelValue, modelOptions, showToast, localize, chatFiles, uploadingFiles.length,
            fileUploading, filesParsing, text, handleSend, onAttachmentAskDone]);

        const handleKeyDown = useCallback(
            (e: KeyboardEvent<HTMLDivElement>) => {
                // While an IME is composing (拼音 / かな / 한글), Enter belongs to the
                // IME: it commits the candidate into the box. Sending on it shipped
                // the raw pinyin instead. The event must also pass through
                // untouched — preventDefault here would swallow the commit.
                // `isComposing` misbehaves in Safari and some IMEs only report the
                // legacy 229 keyCode, so every signal is consulted.
                const composing =
                    isComposingRef.current ||
                    e.nativeEvent.isComposing ||
                    e.key === "Process" ||
                    e.keyCode === 229;
                if (e.key === "Enter" && !e.shiftKey && !composing) {
                    e.preventDefault();
                    if (blockedByRun) return;
                    handleSend();
                }
            },
            [handleSend, blockedByRun]
        );

        // Mirrors useTextarea's guard: true between compositionstart and
        // compositionend, which is the only reliable signal on the browsers where
        // `isComposing` is not.
        const handleCompositionStart = useCallback(() => {
            isComposingRef.current = true;
        }, []);
        const handleCompositionEnd = useCallback(() => {
            isComposingRef.current = false;
        }, []);

        const hasMountedKbs = composerKbs.length > 0 || mountedSkills.length > 0 || mountedTools.length > 0;
        const hasInlineAttachments = ((chatFiles && chatFiles.length > 0) || uploadingFiles.length > 0) && !isLingsi;
        const hasSelectionTags = hasMountedKbs || hasInlineAttachments;

        useImperativeHandle(welcomeExampleRef, (): ApplyChatWelcomeExample => (example) => {
            const editor = textAreaRef.current;
            if (!editor?.isConnected || disabled || isStreaming || isComposingRef.current ||
                sendPendingRef.current?.identity === composerIdentity || attachmentAsk) return 'unavailable';
            const changesMode = taskMode !== example.deepResearch;
            if (changesMode && (!taskModeEntry || !onToggleTaskMode)) return 'researchUnavailable';
            if (taskMode && changesMode && (hasInlineAttachments || fileUploading)) {
                return 'keepAttachments';
            }
            if (!editorActions.current?.replacePrompt(example.prompt)) return 'unavailable';
            if (changesMode) onToggleTaskMode?.();
            editor.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        }, [attachmentAsk, composerIdentity, disabled, fileUploading, hasInlineAttachments, isStreaming,
            onToggleTaskMode, taskMode, taskModeEntry]);

        // Tell the landing page whether the attachment bar is present so it can
        // hide/show the welcome subtitle without shifting the title or input box.
        // useLayoutEffect (not useEffect) so the subtitle hides in the SAME paint
        // the attachment bar appears — otherwise the block is one frame too tall
        // (bar shown + subtitle still visible) and the whole hero visibly jumps.
        useLayoutEffect(() => {
            onSelectionPresenceChange?.(hasSelectionTags);
        }, [hasSelectionTags, onSelectionPresenceChange]);

        return (
            <div className="dsh-chat-input-shell px-4 sm:px-0 pb-1 touch-mobile:px-0 touch-mobile:pb-1 shrink-0 relative">
                {recommendationSlot && showSkillPicker && !skillCatalog.isError && skillCatalog.data && createPortal(
                    <RecommendedSkills
                        skills={skillCatalog.data}
                        selected={dailySkills}
                        disabled={!!disabled || runLocked}
                        onChange={(skills) => {
                            setDailySkills(skills);
                            textAreaRef.current?.focus();
                        }}
                    />,
                    recommendationSlot,
                )}
                {knowledgeAccessMessage && (
                    <p role="status" className="mb-2 text-body-sm text-text-3">{knowledgeAccessMessage}</p>
                )}
                {/* Drag-drop overlay */}
                {isDragging && !runLocked && <DragDropOverlay />}

                {/* Scroll to bottom button — above input */}
                {hasMessages && <div className="absolute -top-10 w-full">
                    <div className="flex justify-center">
                        <Button
                            className="flex items-center h-8 justify-center gap-2 rounded-2xl bg-blue-100 px-4 py-1 font-medium text-blue-main hover:bg-blue-200"
                            onClick={onScrollToBottom}
                        >
                            <ArrowDown className="size-4" />
                            <span className="text-sm">{localize('dshChat.scrollToBottom')}</span>
                        </Button>
                    </div>
                </div>}

                <div
                    onKeyDownCapture={(event) => handleComposerResourceKeyDown(event, !!disabled || blockedByRun, isComposingRef.current)}
                    className={cn(
                        // The composer owns its theme surface through dsh-composer-bg.
                        // z-[1] keeps it above the attached resource strip.
                        "dsh-chat-composer relative z-[1] flex w-full flex-col items-start gap-0 overflow-hidden rounded-2xl border border-border-base p-3",
                        // Soft drop shadow on the landing page (always) and on the
                        // in-conversation input only while it has a mounted knowledge
                        // space / file; otherwise in-conversation inputs stay flat
                        // against the message list.
                        (elevated || hasSelectionTags) && "shadow-[0_0_8px_rgba(3,7,117,0.05)]",
                    )}
                >
                    {hasInlineAttachments && (
                        <AttachmentBar
                            uploadingFiles={uploadingFiles}
                            files={chatFiles || []}
                            onRemoveFile={disabled || blockedByRun ? undefined : (file) => {
                                // clientId, not name: a folder upload can carry the
                                // same file name in several subdirectories.
                                const id = String(file.clientId ?? file.id);
                                inputFilesRef.current?.removeByClientId?.(id);
                                setUploadingFiles((prev) => prev.filter((item) => String(item.clientId ?? item.id) !== id));
                                setChatFiles((prev) => (prev || []).filter((item) => String(item.clientId ?? item.id) !== id));
                            }}
                        />
                    )}

                    {/* File upload area: file list only. Upload entry lives in the
                        "+" menu; keep the picker trigger hidden here. */}
                    {showUpload && (() => {
                        const InputFilesAny = InputFiles as any;
                        const accept = buildChatAccept({
                            enableMedia: !!envConfig?.enable_media_upload,
                            includeOfd: !isLingsi,
                            // Task mode also takes data/config/source files: it has a
                            // workspace and a code interpreter to use them with. Daily
                            // chat has neither, and would fail the turn on parse.
                            taskMode,
                        });
                        return <InputFilesAny
                            ref={inputFilesRef}
                            v={""}
                            showVoice={showVoice}
                            accepts={accept}
                            disabled={filesDisabled}
                            hideTrigger
                            hideList
                            uploadMode={isLingsi ? 'linsight' : 'workstation'}
                            allowFolderUpload={taskMode}
                            uploadSizeLimits={resolveUploadSizeLimits(envConfig)}
                            size={envConfig?.uploaded_files_maximum_size || 200}
                            onFilesStateChange={(currentFiles: any[] = []) => {
                                if (!mountedRef.current) return;
                                const pending = currentFiles
                                    .filter((f) => f?.isUploading)
                                    .map((f) => ({
                                        id: String(f.id),
                                        clientId: String(f.id),
                                        name: String(f.name || ""),
                                        // Drives the folder chip grouping in AttachmentBar.
                                        ...(f.relativePath ? { relative_path: f.relativePath } : {}),
                                        ...(f.previewUrl ? { previewUrl: f.previewUrl } : {}),
                                        ...(f.mediaPreviewUrl ? { mediaPreviewUrl: f.mediaPreviewUrl } : {}),
                                        ...(f.mediaCoverUrl ? { mediaCoverUrl: f.mediaCoverUrl } : {}),
                                        ...(f.cover_filepath ? { cover_filepath: f.cover_filepath } : {}),
                                        ...(f.mediaDurationSec != null ? { mediaDurationSec: f.mediaDurationSec } : {}),
                                    }));
                                setUploadingFiles(pending);

                                const completed = currentFiles
                                    .filter((f) => !f?.isUploading && f?.filePath)
                                    .map((f) => ({
                                        clientId: String(f.id),
                                        file_id: f.fileId || f.id,
                                        filepath: f.filePath,
                                        type: f.type,
                                        name: f.name,
                                        filename: f.name,
                                        file_name: f.name,
                                        // Folder upload: kept for the chip grouping AND threaded
                                        // to the backend so the workspace rebuilds the tree.
                                        relative_path: f.relativePath && f.relativePath !== f.name
                                            ? f.relativePath
                                            : undefined,
                                        size: f.size,
                                        parsing_status: f.parsingStatus || 'completed',
                                        parsingState:
                                            f.parsingStatus && !['completed', 'failed'].includes(f.parsingStatus)
                                                ? 'parsing'
                                                : undefined,
                                        previewUrl: f.previewUrl,
                                        mediaPreviewUrl: f.mediaPreviewUrl,
                                        mediaCoverUrl: f.mediaCoverUrl,
                                        cover_filepath: f.cover_filepath,
                                        mediaDurationSec: f.mediaDurationSec,
                                    }));
                                if (completed.length) {
                                    setFileUploading(pending.length > 0);
                                    setChatFiles(completed);
                                }
                            }}
                            onChange={(files: any) => {
                                // An abandoned composer's upload may finish late.
                                if (!mountedRef.current) return;
                                if (files === null) {
                                    setFileUploading(true);
                                    return;
                                }
                                setFileUploading(false);
                                setChatFiles(files?.length ? files : []);
                            }}
                        />;
                    })()}

                    <div className="dsh-composer-writing">
                        <ComposerEditor
                            ref={textAreaRef}
                            actionsRef={editorActions}
                            value={text}
                            references={references}
                            onReferencesChange={onReferencesChange}
                            onChange={(next) => { voice.handleEdit(next); setText(next); }}
                            onKeyDown={handleKeyDown}
                            onCompositionStart={() => { voice.compositionStart(); handleCompositionStart(); }}
                            onCompositionEnd={() => { voice.compositionEnd(); handleCompositionEnd(); }}
                            onPaste={handlePaste}
                            onScroll={handleTextareaScroll}
                            disabled={disabled || blockedByRun}
                            placeholder={placeholder || (allowConfiguration ? bsConfig?.inputPlaceholder || localize("dshChat.placeholder") : localize("dshChat.followupPlaceholder"))}
                            className={cn(size === 'mini' && 'min-h-0', removeFocusRings,
                                isTextareaScrollable && isTextareaScrolling && 'scroll-on-scroll')}
                        />
                    </div>

                    <div className="dsh-composer-toolbar flex h-7 min-h-7 w-full min-w-0 items-center justify-between gap-1 touch-mobile:gap-0.5">
                        {/* Toolbar：flex-1 + overflow-hidden，避免与右侧语音/发送横向重叠 */}
                        <div ref={toolbarRef} className="input-bottom-left flex min-w-0 flex-1 items-center gap-1 overflow-hidden">
                            {/* Add files and knowledge spaces to the conversation context. */}
                            {!isLingsi && onSelectedOrgKbsChange && (
                                <ChatResourceMenu
                                    onReturnEditorFocus={() => editorActions.current?.focusAtSelection()}
                                    availableTools={Array.isArray(bsConfig?.tools) ? bsConfig.tools : undefined}
                                    showTools={showToolPicker}
                                    showResearch={taskModeEntry}
                                    researchActive={taskMode}
                                    onResearchChange={onToggleTaskMode ?? (() => navigate('/c/new'))}
                                    showKnowledgeSelection={knowledgeBase}
                                    disabled={!!disabled}
                                    value={selectedOrgKbs}
                                    onChange={onSelectedOrgKbsChange}
                                    showFileUpload={showUpload}
                                    fileUploadDisabled={filesDisabled}
                                    fileUploadDisabledReason={runLocked ? localize('runComposer.uploadLocked') : undefined}
                                    onFileUploadClick={() => inputFilesRef.current?.openPicker?.()}
                                    // Folder upload is task-mode only: daily chat has no agent
                                    // workspace to rebuild the directory tree in.
                                    onFolderUploadClick={taskMode
                                        ? () => inputFilesRef.current?.openFolderPicker?.()
                                        : undefined}
                                >
                                    {/* Selecting a skill keeps the current mode. */}
                                    {showSkillPicker ? <ChatSkillSelector menu
                                            selected={dailySkills} disabled={!!disabled}
                                            onChange={setDailySkills} />
                                        : null}
                                </ChatResourceMenu>
                            )}


                        </div>

                        {/* Send / Stop / Voice — 固定宽度列，不参与挤压 */}
                        <div className="dsh-composer-trailing flex shrink-0 items-center gap-1.5 touch-mobile:gap-1">
                            {/* Media parsing hint — sits left of the model select so the
                                send button's disabled state has a visible reason. */}
                            {(isParsingMedia || filesParsing) && (
                                <span className="inline-flex items-center gap-1 whitespace-nowrap text-xs text-primary">
                                    <Outlined.Loading className="size-3.5 animate-spin" />
                                    {localize('com_chat.media_parsing')}
                                </span>
                            )}
                            {runComposer && !auditBelowInput && (
                                <ChatRetentionHint label={auditLabel} />
                            )}
                            {/* Model select */}
                            {modelSelect && modelOptions && !isLingsi && (() => {
                                const picker = (
                                    <AiModelSelect
                                        disabled={!!disabled || runLocked}
                                        disabledReason={runLocked ? localize('runComposer.modelLocked') : undefined}
                                        value={modelValue}
                                        options={modelOptions}
                                        onChange={onModelChange!}
                                        onAutoChange={onModelAutoChange}
                                    />
                                );
                                return defaultModelNotice && !taskMode && !disabled
                                    ? <DefaultModelNotice modelId={modelValue} options={modelOptions}>{picker}</DefaultModelNotice>
                                    : picker;
                            })()}
                            {isStreaming && (
                                <button
                                    type="button"
                                    className="dsh-composer-submit btn-brand-primary rounded-full bg-primary p-1 text-text-primary outline-offset-4 transition-all duration-200 disabled:cursor-not-allowed disabled:bg-fill-3 disabled:text-text-3 disabled:opacity-100"
                                    onClick={onStop}
                                    aria-label="Stop generating"
                                    data-testid="chat-stop-button"
                                >
                                    <svg
                                        width="24"
                                        height="24"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        xmlns="http://www.w3.org/2000/svg"
                                        className="icon-lg text-surface-primary"
                                    >
                                        <rect
                                            x="7"
                                            y="7"
                                            width="10"
                                            height="10"
                                            rx="1.25"
                                            fill="currentColor"
                                        />
                                    </svg>
                                </button>
                            )}
                            {/* Conversation page: the send button stays next to the stop button. */}
                            {(runComposer || !isStreaming) && (
                                <div className="flex items-center gap-2">
                                {showVoice && (
                                    <SpeechToTextComponent
                                        {...voice.props}
                                        disabled={disabled || isParsingMedia}
                                        realtime={!!modelData?.asr_model?.realtime}
                                        modelId={modelData?.asr_model?.id}
                                    />
                                )}
                                <button
                                    type="button"
                                    onClick={handleSend}
                                    disabled={
                                        voice.busy || !text?.trim() ||
                                        disabled ||
                                        isParsingMedia ||
                                        fileUploading ||
                                        filesParsing
                                    }
                                    className="dsh-composer-submit dsh-composer-send btn-brand-primary"
                                    aria-label="Send message"
                                    data-testid="send-button"
                                >
                                    <ComposerSendIcon />
                                </button>
                                </div>
                            )}
                        </div>
                    </div>
                </div>
                {runComposer && auditBelowInput && (
                    <div className="dsh-chat-audit-indicator mt-1 flex items-center justify-center gap-1.5 text-caption text-text-3">
                        <ShieldAlert aria-hidden="true" className="size-3.5 shrink-0" />
                        <span>{auditLabel}</span>
                    </div>
                )}
            </div>
        );
    }
);

AiChatInput.displayName = "AiChatInput";

export default AiChatInput;
