/**
 * Single message bubble for user / assistant messages.
 */
import {
    BotIcon,
    ChevronLeftIcon,
    ChevronRightIcon,
} from "lucide-react";
import { memo, useCallback, useMemo, type ReactNode } from "react";
import { MessageTime } from "./MessageTime";
import DeepThinkingGroup from "~/components/Chat/Messages/DeepThinkingGroup";
import ThinkingContent from "~/components/Chat/Messages/ThinkingContent";
import { groupEventsForDisplay, type DisplayBlock } from "~/components/Chat/Messages/groupEvents";
import { AskedQuestionRow } from "~/components/Chat/Messages/AskedQuestionRow";
import { ClientChatMarkdown } from "~/pages/appChat/components/ClientChatMarkdown";
import { CompactMarkdownImage } from "~/components/Chat/Messages/Content/LegacyMarkdownImages";
import CitationReferencesDrawer, { type CitationReferencesDesktopPayload } from "~/components/Chat/Messages/Content/CitationReferencesDrawer";
import SearchWebUrls from "~/components/Chat/Messages/Content/SearchWebUrls";
import { QueueCard } from "~/components/Linsight/Execution/QueueCard";
import { TaskTurnPanel } from "~/components/Linsight/Execution/TaskTurnPanel";
import { useRunQueuePosition } from "~/hooks/useRunQueuePosition";
import type { ArtifactFile } from "~/components/Linsight/Artifacts/artifactUtils";
import { UserAvatar } from "@bisheng/ui";
import { resolveUserAvatarUrl } from "@bisheng/identity";
import { useShareContext } from "~/Providers/ShareContext";
import { resolveChatAuthor } from "~/utils/chatAuthor";
import { TextToSpeechButton } from "~/components/Voice/TextToSpeechButton";
import { ChatErrorCard, isTransientErrorType } from "~/components/ChatErrorCard";
import { MessageFeedbackButtons } from "~/components/Chat/MessageFeedbackButtons";
import { likeChatApi, disLikeCommentApi } from "~/api/apps";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import { useAuthContext, useLocalize } from "~/hooks";
import { useMessageSelection } from "~/hooks/useMessageSelection";
import { queueIdOf } from "~/hooks/unifiedRun";
import { selectIsMessageQueued, useRunStore } from "~/store/runStore";
import { MessageQueuedNote, RunStoppedNote } from "./RunMessageNotes";
import { InsertedUserMessage } from "./Messages/InsertedUserMessage";
import { useRunPage } from "~/components/Chat/runPageContext";
import {
    ExportSelectionButton,
    MessageCheckbox,
} from "~/components/Chat/MessageSelection";
import { cn } from "~/utils";
import { CopyButton } from "~/components/Chat/MessageCopyButton";
import type { AgentEvent, ChatMessage } from "~/api/chatApi";
import { UserMessageReferences } from "~/components/Chat/Messages/UserMessageReferences";
import { InlineChatReference } from "~/components/Chat/InlineChatReference";
import { MediaAttachmentChip, isMediaChipFile } from "~/components/Chat/attachments/MediaAttachmentChip";
import { MessageAttachments } from "~/components/Chat/attachments/MessageAttachments";
import { ChatHistoryFileRow } from "~/components/Chat/attachments/ChatHistoryFileRow";
import { renderGeneratedFileLink } from "~/components/Chat/attachments/GeneratedFileLink";
import { isImageFileName } from "~/components/ui/icon/File/FileIcon";
import { MessageImage } from "~/components/Chat/Messages/Content/MessageImage";
import { ServiceBusyNotice } from "~/components/ServiceBusyNotice";
import { Outlined } from "bisheng-icons";

// Transient/retryable backend error codes surfaced by daily-mode chat — LLM rate
// limit (12046), generic busy (429/503), thread-pool full (10540), dept concurrency
// (12045). Only consulted when the envelope carried no `error_type` (an older
// backend, or a domain error that doesn't classify itself): a retryable code still
// has to reach the calm "busy" card rather than the red failure one.
const RETRYABLE_ERROR_CODES = new Set([12046, 429, 503, 10540, 12045]);

/** `source` the backend stamps on files the code interpreter attached to an answer. */
const GENERATED_FILE_SOURCE = "code_interpreter";

/**
 * Attachment list of a message. Every attachment — pictures, media,
 * documents — keeps its type-specific preview in order: right-aligned above a
 * user bubble (uploads), left-aligned under an answer (files the code
 * interpreter produced). No horizontal scroll and no cap of its own: the row
 * wraps at the bubble's width, exactly as the picture row always did.
 */
function UploadedFileList({ files, conversationId, onPreviewFile, align = "end" }: { files: any[]; conversationId?: string; onPreviewFile?: (file: ArtifactFile) => void; align?: "start" | "end" }) {
    if (!files || files.length === 0) return null;

    return (
        <div className={cn("flex flex-wrap gap-2", align === "end" ? "mb-2 mt-1 justify-end" : "mt-2 justify-start")}>
            {files.map((file, i) => {
                const name = file.name || file.file_name;
                // Pictures keep their own component: the link stored on the message
                // expires, so it is re-issued at render time — a plain <img> on the
                // stored URL is what used to show "图片已失效".
                if (isImageFileName(name)) {
                    return (
                        <MessageImage
                            key={file.file_id ?? `image-${i}`}
                            conversationId={conversationId}
                            fileId={file.file_id}
                            altText={name}
                            initialUrl={file.filepath || file.file_path || file.file_url}
                        />
                    );
                }
                if (isMediaChipFile(file)) {
                    return <MediaAttachmentChip key={`media-${i}`} file={file} variant="message" />;
                }
                return <ChatHistoryFileRow key={file.file_id ?? `file-${i}`} file={file} conversationId={conversationId} onPreviewFile={onPreviewFile} />;
            })}
        </div>
    );
}

interface AiMessageBubbleProps {
    message: ChatMessage;
    isLatest?: boolean;
    isStreaming?: boolean;
    onRegenerate?: () => void;
    // Sibling paging
    siblingIdx?: number;
    siblingCount?: number;
    setSiblingIdx?: (idx: number) => void;
    /** Knowledge space AI: gray user bubble, borderless assistant, 14px body, full width */
    knowledgeChatLayout?: boolean;
    showComposerAttachments?: boolean;
    /** Show the export-session entry under assistant messages. Only the full
        homepage/task chat opts in; the lightweight knowledge/file/article docks
        and the share view leave it off. */
    allowExport?: boolean;
    /** F075: copying an answer also drops unresolved [Sn] citation handles.
        Only the daily chat (and its share view) opts in; knowledge / channel
        docks never produce handles and keep their copy text as is. */
    stripCitationHandlesOnCopy?: boolean;
    /** Show the 点赞/点踩 feedback buttons under assistant answers. Default true;
        the read-only anonymous share view passes false. */
    allowFeedback?: boolean;
    onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
    activeCitationMessageId?: string | null;
    /** F035: preview a task-turn document in the inline workspace panel (ChatView
        owns it) — a conversation doc link opens the file directly, no drawer. */
    onPreviewFile?: (file: ArtifactFile) => void;
    /** When true, persisted user messages can be edited and resent. */
    editable?: boolean;
    onEditMessage?: (message: ChatMessage) => void;
}

function canEditUserMessage(message: ChatMessage): boolean {
    return /^[1-9]\d*$/.test(String(message.messageId)) && !!message.text?.trim();
}

// --- Sibling Switch (prev / next paging) ---
function SiblingSwitch({
    siblingIdx,
    siblingCount,
    setSiblingIdx,
}: {
    siblingIdx: number;
    siblingCount: number;
    setSiblingIdx: (idx: number) => void;
}) {
    if (siblingCount <= 1) return null;
    return (
        <div className="flex items-center gap-1 text-xs text-gray-400">
            <button
                type="button"
                className="p-0.5 rounded hover:bg-gray-100 disabled:opacity-30"
                onClick={() => setSiblingIdx(siblingIdx - 1)}
                disabled={siblingIdx === 0}
            >
                <ChevronLeftIcon size={14} />
            </button>
            <span className="tabular-nums text-[11px]">{siblingIdx + 1} / {siblingCount}</span>
            <button
                type="button"
                className="p-0.5 rounded hover:bg-gray-100 disabled:opacity-30"
                onClick={() => setSiblingIdx(siblingIdx + 1)}
                disabled={siblingIdx === siblingCount - 1}
            >
                <ChevronRightIcon size={14} />
            </button>
        </div>
    );
}

/**
 * Parse a leading `:::tag {"id":..,"name":".."}:::` block out of a user
 * message and return the chip data + remaining text. The same on-the-wire
 * encoding is produced by `useFolderChat.sendMessage` and rebuilt from
 * persisted history in `parseStreamHistoryItem`, so the chip survives reloads.
 */
function parseUserMessageText(text: string): {
    tag: { id: number; name: string } | null;
    bodyText: string;
} {
    if (!text) return { tag: null, bodyText: "" };
    const match = text.match(/^:::tag\s*([\s\S]*?):::\s*\n?/);
    if (!match) return { tag: null, bodyText: text };
    let tag: { id: number; name: string } | null = null;
    try {
        const parsed = JSON.parse(match[1].trim());
        if (parsed && typeof parsed.name === "string") {
            tag = { id: Number(parsed.id) || 0, name: parsed.name };
        }
    } catch {
        // Malformed tag block — fall through and treat the whole thing as text
        return { tag: null, bodyText: text };
    }
    return { tag, bodyText: text.slice(match[0].length) };
}

/**
 * Parse :::thinking xxx::: and :::web xxx::: from message text.
 * Returns { thinkingContent, webContent, regularContent }.
 */
function parseMessageText(text: string) {
    if (!text) return { thinkingContent: "", webContent: [] as any[], regularContent: "" };

    // Extract thinking block
    const thinkingMatch = text.match(/:::thinking([\s\S]*?):::/);
    let regularContent = text;
    if (thinkingMatch) {
        regularContent = text.replace(/:::thinking[\s\S]*?:::/, "").trim();
    }

    // Extract web block
    let webContent: any[] = [];
    const webMatch = regularContent.match(/:::web([\s\S]*?):::/);
    if (webMatch) {
        regularContent = regularContent.replace(/:::web[\s\S]*?:::/, "").trim();
        try {
            const str = webMatch[1].trim();
            webContent = str ? JSON.parse(str) : [];
        } catch (e) {
            console.warn("[AiChat] Failed to parse web content:", e);
        }
    }

    return {
        thinkingContent: thinkingMatch ? thinkingMatch[1].trim() : "",
        webContent,
        regularContent,
    };
}

/**
 * Render the agent-native timeline: walk `events` as display blocks and emit
 * a `DeepThinkingGroup` per non-text run + a lightweight `<Markdown>` per
 * intermediate text block. The LAST text block (if events ends with text)
 * is rendered separately by the bubble's main `<Markdown>` body so that
 * citations / copy / voice still attach to the final answer.
 */
/** Knowledge-space and subscription assistants box inline images (click to enlarge). */
const renderCompactImage = (image: { src?: string; alt?: string; title?: string }) => <CompactMarkdownImage {...image} />;

function AgentTimeline({
    events,
    isStreaming,
    finalTextIdx,
    messageId,
    compactImages,
}: {
    events: AgentEvent[];
    isStreaming: boolean;
    /** Passed to each intermediate Markdown block; see Markdown's prop. */
    compactImages?: boolean;
    /** Index in `blocks` of the trailing text block to skip (rendered by the
     * main bubble Markdown). -1 if no such block. */
    finalTextIdx: number;
    /** Bubble's message id, used to namespace intermediate Markdown blocks. */
    messageId: string;
}) {
    const blocks: DisplayBlock[] = groupEventsForDisplay(events);
    const lastGroupIdx = (() => {
        for (let i = blocks.length - 1; i >= 0; i--) {
            if (blocks[i].kind === "group") return i;
            // A group above a message the user sent in is finished: the run's next work renders below it.
            if (blocks[i].kind === "user_message") return -1;
        }
        return -1;
    })();

    if (blocks.every((block, index) => block.kind === "text" && index === finalTextIdx)) return null;

    return (
        <div className="mb-3 flex w-full min-w-0 flex-col gap-3">
            {blocks.map((block, i) => {
                if (block.kind === "text") {
                    if (i === finalTextIdx) return null;
                    return (
                        <ClientChatMarkdown
                            key={`text-${i}`}
                            content={block.content}
                            webContent={[]}
                            messageId={`${messageId}-intermediate-${i}`}
                            readOnly={false}
                            renderImage={compactImages ? renderCompactImage : undefined}
                        />
                    );
                }
                if (block.kind === "question") {
                    return <AskedQuestionRow key={`ask-${i}`} event={block.event} />;
                }
                if (block.kind === "user_message") {
                    return <InsertedUserMessage key={`user-${i}`} text={block.text} />;
                }
                return (
                    <DeepThinkingGroup
                        key={`grp-${i}`}
                        events={block.events}
                        isStreaming={isStreaming && i === lastGroupIdx && finalTextIdx === -1}
                    />
                );
            })}
        </div>
    );
}

const AiMessageBubble = memo(
    ({
        message,
        isLatest,
        isStreaming,
        onRegenerate,
        siblingIdx,
        siblingCount,
        setSiblingIdx,
        knowledgeChatLayout,
        showComposerAttachments,
        allowExport,
        stripCitationHandlesOnCopy,
        allowFeedback = true,
        onOpenCitationPanel,
        activeCitationMessageId,
        onPreviewFile,
        editable,
        onEditMessage,
    }: AiMessageBubbleProps) => {
        const isUser = message.isCreatedByUser;

        if (isUser) {
            return (
                <UserBubble
                    message={message}
                    siblingIdx={siblingIdx}
                    siblingCount={siblingCount}
                    setSiblingIdx={setSiblingIdx}
                    knowledgeChatLayout={knowledgeChatLayout}
                    showComposerAttachments={showComposerAttachments}
                    onPreviewFile={onPreviewFile}
                    onEdit={
                        editable && onEditMessage && canEditUserMessage(message)
                            ? () => onEditMessage(message)
                            : undefined
                    }
                />
            );
        }
        return (
            <AssistantBubble
                message={message}
                isLatest={isLatest}
                isStreaming={isStreaming}
                onRegenerate={onRegenerate}
                siblingIdx={siblingIdx}
                siblingCount={siblingCount}
                setSiblingIdx={setSiblingIdx}
                knowledgeChatLayout={knowledgeChatLayout}
                allowExport={allowExport}
                stripCitationHandlesOnCopy={stripCitationHandlesOnCopy}
                allowFeedback={allowFeedback}
                onOpenCitationPanel={onOpenCitationPanel}
                activeCitationMessageId={activeCitationMessageId}
                onPreviewFile={onPreviewFile}
            />
        );
    }
);

AiMessageBubble.displayName = "AiMessageBubble";

// ==================== User Bubble ====================
function UserBubble({
    message,
    siblingIdx,
    siblingCount,
    setSiblingIdx,
    knowledgeChatLayout,
    showComposerAttachments,
    onPreviewFile,
    onEdit,
}: {
    message: ChatMessage;
    siblingIdx?: number;
    siblingCount?: number;
    setSiblingIdx?: (idx: number) => void;
    knowledgeChatLayout?: boolean;
    showComposerAttachments?: boolean;
    onPreviewFile?: (file: ArtifactFile) => void;
    onEdit?: () => void;
}) {
    const localize = useLocalize();
    const { user } = useAuthContext();
    const { isSharedConvo } = useShareContext();
    const author = resolveChatAuthor(message, isSharedConvo ? undefined : user);
    // F004 AC-13/AC-14: sent while a run was busy and not read by the agent yet.
    // The store only holds conversations whose run events the page follows.
    const queued = useRunStore(selectIsMessageQueued(message.conversationId ?? "", queueIdOf(message)));

    // F028: render selection checkbox at the left margin when selection mode
    // is active for this conversation. ``mr-auto`` keeps the user bubble
    // right-aligned regardless of whether the checkbox is mounted.
    const { isActiveForChat } = useMessageSelection();
    const showCheckbox =
        !!message.conversationId &&
        isActiveForChat(message.conversationId);

    const composerReferences = message.composerReferences;
    // Knowledge chat history may still contain the older tag prefix.
    const { tag, bodyText } = useMemo(
        () => composerReferences?.length ? { tag: null, bodyText: message.text } : parseUserMessageText(message.text || ""),
        [composerReferences, message.text]
    );

    return (
        <div className={cn("dsh-user-message flex justify-end py-3 items-start gap-2", knowledgeChatLayout ? "w-full px-0" : "px-4")}>
            {showCheckbox && message.conversationId && (
                <MessageCheckbox
                    chatId={message.conversationId}
                    messageId={message.messageId}
                    className="mr-auto mt-2 shrink-0"
                />
            )}
            {/* Mobile: cap the bubble so its left edge keeps a 40px gap from the
                content area (long URLs were overflowing off the left edge). */}
            <div className={cn("flex min-w-0 flex-col items-end touch-mobile:max-w-[calc(100%-40px)]", knowledgeChatLayout ? "max-w-[min(92%,56rem)]" : "max-w-[80%]")}>
                {showComposerAttachments
                    ? <MessageAttachments files={message.files} conversationId={message.conversationId} onPreviewFile={onPreviewFile} />
                    : <UploadedFileList files={message.files || []} conversationId={message.conversationId} onPreviewFile={onPreviewFile} />}
                {/* min-w-0: without it this flex row's `min-width: auto` floors at
                    the URL's (unbreakable) min-content width, defeating the bubble's
                    max-width and letting long content overflow off the left edge. */}
                <div className="flex min-w-0 gap-3">
                    {/* Avatar (hidden by style only) */}
                    <div className="hidden shrink-0 flex justify-center">
                        <UserAvatar className="size-6" fallbackClassName="text-caption" name={author.name} src={author.avatar} />
                    </div>
                    {/* Content */}
                    <div className="flex-1 min-w-0">
                        {/* Name (hidden by style only) */}
                        <div className="hidden rc-name select-none font-semibold text-base">{author.name}</div>
                        <div
                            className={cn(
                                // w-fit: the text bubble hugs its own content and stays
                                // independent of the (possibly wider) file card above it.
                                // overflow-wrap:anywhere (not break-words): break-word
                                // doesn't shrink min-content, so w-fit/fit-content keeps
                                // sizing the box to a long unbreakable URL and max-width
                                // can't clamp it — `anywhere` reduces min-content so the
                                // box shrinks and the URL wraps inside max-w-full.
                                "dsh-user-bubble w-fit max-w-full px-3 py-2 whitespace-pre-wrap [overflow-wrap:anywhere] rounded-lg",
                                knowledgeChatLayout
                                    ? "bg-[#F2F3F5] text-[#4E5969] text-[14px] leading-[22px]"
                                    : "rounded-[10px] bg-blue-500/[0.07] text-[#1d2129] text-sm"
                            )}
                        >
                            {tag && <InlineChatReference kind="tag" label={`#${tag.name}`} />}
                            {composerReferences?.length
                                ? <UserMessageReferences text={bodyText} references={composerReferences} />
                                : bodyText}
                        </div>
                    </div>
                </div>
                {queued && <MessageQueuedNote />}
                {/* Action buttons */}
                <div className="dsh-message-actions flex items-center justify-end gap-1 mt-1.5">
                    <MessageTime message={message} />
                    <CopyButton text={tag ? `#${tag.name} ${bodyText}` : message.text} />
                    {onEdit && (
                        <button
                            type="button"
                            className="dsh-message-action"
                            title={localize("com_ui_edit")}
                            aria-label={localize("com_ui_edit")}
                            onClick={onEdit}
                        >
                            <Outlined.Edit size={15} />
                        </button>
                    )}
                    {siblingIdx !== undefined && siblingCount !== undefined && setSiblingIdx && (
                        <SiblingSwitch siblingIdx={siblingIdx} siblingCount={siblingCount} setSiblingIdx={setSiblingIdx} />
                    )}
                </div>
            </div>
        </div>
    );
}

// ==================== Assistant Bubble ====================
function AssistantBubble({
    message,
    isLatest: isLatestProp,
    isStreaming: isStreamingProp,
    onRegenerate,
    siblingIdx,
    siblingCount,
    setSiblingIdx,
    knowledgeChatLayout,
    allowExport,
    stripCitationHandlesOnCopy,
    allowFeedback = true,
    onOpenCitationPanel,
    activeCitationMessageId,
    onPreviewFile,
}: {
    message: ChatMessage;
    isLatest?: boolean;
    isStreaming?: boolean;
    onRegenerate?: () => void;
    siblingIdx?: number;
    siblingCount?: number;
    setSiblingIdx?: (idx: number) => void;
    knowledgeChatLayout?: boolean;
    allowExport?: boolean;
    stripCitationHandlesOnCopy?: boolean;
    allowFeedback?: boolean;
    onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
    activeCitationMessageId?: string | null;
    onPreviewFile?: (file: ArtifactFile) => void;
}) {
    const localize = useLocalize();
    // F004: the answer row of a run in progress carries `liveRunId` until the run
    // ends. It stops being the last row once the user sends a message into the
    // run, so its streaming state cannot depend on its position in the list.
    const isLiveRun = message.liveRunId !== undefined;
    const isLatest = isLiveRun || isLatestProp;
    const isStreaming = isLiveRun || isStreamingProp;
    // F004 (T061): on a page that follows run events a stored deep-research turn
    // is review only; the turn in progress is this same row fed by the run store.
    const runPage = useRunPage();
    const isLiveTaskRow = isLiveRun && message.category === "task";
    // AC-36: a deep-research run that has produced nothing yet may still wait in
    // the worker queue; its position is asked for until work starts.
    const liveTaskIdle = useRunStore((state) => {
        if (!isLiveTaskRow || !message.conversationId) return false;
        const run = state.conversations[message.conversationId]?.run;
        if (!run || run.runId !== message.liveRunId || run.status !== "running") return false;
        return !run.text && run.thinking.length === 0 && run.toolCalls.length === 0 && run.plan.length === 0;
    });
    const queuePosition = useRunQueuePosition(message.conversationId, liveTaskIdle);

    // Prefer the backend's own classification; fall back to the status code so
    // pre-classification backends still split busy-vs-failed correctly, and land
    // on the chat-flavoured generic copy when neither says anything.
    const resolvedErrorType = message.errorType
        || (message.errorCode !== undefined && RETRYABLE_ERROR_CODES.has(message.errorCode)
            ? "rate_limit"
            : "chat_unknown");

    // A transient/retryable failure (rate limit / busy) renders as the calm neutral
    // notice + Retry instead of the red error card.
    const isTransientError = !!message.error && isTransientErrorType(resolvedErrorType);

    // v2.5 Agent-native detection — when a message has structured fields set
    // (populated from the run events or by the getAgentMessages history
    // loader), skip the legacy :::thinking:::/:::web::: regex parsing and let
    // the dedicated components own those sections.
    const isAgentNative = useMemo(() => {
        if (message.category === "agent_answer" || isLiveTaskRow) return true;
        return Array.isArray(message.events) && message.events.length > 0;
    }, [message.category, message.events, isLiveTaskRow]);

    // Parse :::thinking::: and :::web::: from the raw text (legacy path only).
    // Agent-native path still needs to strip the legacy envelope because the
    // SSE hook keeps writing `:::thinking…:::\n> ⏳/✅` status lines into
    // `text` for backward compat — rendering them here would duplicate the
    // thinking header + tool call cards in the message body.
    const { thinkingContent, webContent, regularContent, finalTextIdx } = useMemo(() => {
        if (isAgentNative) {
            const evs = message.events ?? [];
            const blocks = groupEventsForDisplay(evs);

            // New format: events array contains text items. The "final" body
            // is rendered by the main <Markdown> outside the timeline ONLY
            // when events end with a text block. Any non-trailing text block
            // (mid-stream ReAct: text → tool → text) renders inline inside
            // the timeline.
            const last = blocks[blocks.length - 1];
            if (last && last.kind === "text") {
                return {
                    thinkingContent: "",
                    webContent: [],
                    regularContent: last.content,
                    finalTextIdx: blocks.length - 1,
                };
            }

            // Legacy: events without text items. Strip the legacy envelope
            // out of message.text and use that as the body (today's behaviour).
            const raw = message.text || "";
            const stripped = raw
                .replace(/:::thinking[\s\S]*?:::/g, "")
                .replace(/^>\s*[⏳✅⚠️][^\n]*\n?/gm, "")
                .trimStart();
            return {
                thinkingContent: "",
                webContent: [],
                regularContent: stripped,
                finalTextIdx: -1,
            };
        }
        return { ...parseMessageText(message.text || ""), finalTextIdx: -1 };
    }, [message.text, message.events, isAgentNative]);

    // True only when `regularContent` came from the events timeline's trailing
    // text block — i.e. it is a real answer the model streamed in. Every other
    // path falls back to `message.text`, which `onError` overwrites with the
    // error copy, so `regularContent` alone can't tell answer from error text.
    const hasAnswerBody = finalTextIdx >= 0 && !!regularContent;

    // What the failure notice says. When an answer body survived, the specific
    // provider error is noise — what matters is that the answer is cut short.
    const errorNotice = hasAnswerBody
        ? localize("workstation.chat.answer_interrupted")
        : message.errorText || regularContent || localize("workstation.chat.answer_failed");

    // A failure the backend neither classified (`error_type`) nor attached a raw
    // exception to: all we have is one human-readable line (a translated
    // api_errors code, "connection lost", …). Show that line as the card's
    // description — no per-type explanation, no hint, nothing to disclose.
    const plainFailureText = message.errorText || regularContent || localize("workstation.chat.answer_failed");
    const isPlainFailure = !hasAnswerBody && !message.errorType && !message.errorDetail;

    const { data: bsConfig } = useGetBsConfig()
    const assistantAvatar = resolveUserAvatarUrl(bsConfig?.assistantIcon?.image, __APP_ENV__.BASE_URL);

    const generatedFiles = useMemo(
        () => (message.files || []).filter((file) => file?.source === GENERATED_FILE_SOURCE),
        [message.files],
    );
    const renderFileLink = useCallback(
        (href: string, children: ReactNode) =>
            renderGeneratedFileLink(generatedFiles, href, children, {
                conversationId: message.conversationId,
                onPreviewFile,
            }),
        [generatedFiles, message.conversationId, onPreviewFile],
    );

    const modelName = message.sender || "AI";
    const isWaitingFirstToken =
        isStreaming &&
        isLatest &&
        !message.error &&
        !regularContent &&
        !thinkingContent &&
        webContent.length === 0;

    // Show a "等待模型响应…" pill while the request is in flight but no
    // tokens / events have landed yet. Disappears as soon as anything
    // streams in (events.length > 0 || regularContent).
    const showWaiting =
        queuePosition === null &&
        !!isStreaming &&
        !!isLatest &&
        !message.error &&
        !regularContent &&
        !(Array.isArray(message.events) && message.events.length > 0);

    // F028: per-message selection checkbox.
    const { isActiveForChat } = useMessageSelection();
    const showCheckbox =
        !!message.conversationId &&
        isActiveForChat(message.conversationId);

    // F035 Track J (TJ-7): task turn — render the embedded linsight execution
    // panel by SV instead of the agent/legacy text rendering. The user question
    // bubble is the preceding (daily) user row; this row owns the rich panel.
    // F004 (T061): a `task` row that carries `liveRunId` is the run in progress
    // and falls through to the shared timeline below.
    if (message.category === "task" && !isLiveTaskRow) {
        return (
            <div className={cn("dsh-assistant-message flex justify-start py-3 items-start gap-2", knowledgeChatLayout ? "w-full px-0" : "px-4")}>
                {showCheckbox && message.conversationId && (
                    <MessageCheckbox
                        chatId={message.conversationId}
                        messageId={message.messageId}
                        className="mt-2 shrink-0"
                    />
                )}
                <div className={cn("min-w-0", knowledgeChatLayout ? "w-full max-w-none" : "max-w-[80%]")}>
                    <TaskTurnPanel
                        versionId={message.linsightSessionVersionId || ""}
                        liked={message.liked}
                        allowFeedback={allowFeedback}
                        conversationId={message.conversationId}
                        answer={message.text}
                        onPreviewFile={onPreviewFile}
                        liveChannel={!runPage}
                    />
                </div>
            </div>
        );
    }

    return (
        <div className={cn("dsh-assistant-message flex justify-start py-3 items-start gap-2", knowledgeChatLayout ? "w-full px-0" : "px-4")}>
            {showCheckbox && message.conversationId && (
                <MessageCheckbox
                    chatId={message.conversationId}
                    messageId={message.messageId}
                    className="mt-2 shrink-0"
                />
            )}
            <div className={cn("min-w-0", knowledgeChatLayout ? "w-full max-w-none" : "max-w-[80%]")}>
                {/* Avatar + name kept but hidden via style only */}
                <div className="hidden gap-3">
                    <div className="shrink-0 w-6 h-6 rounded-full flex items-center justify-center">
                        {assistantAvatar ? <img src={assistantAvatar} alt="" />
                            : <BotIcon size={16} className="text-black" />}
                    </div>
                    <div className="model-name select-none font-semibold text-base">{modelName}</div>
                </div>

                {/* v2.5 Agent-native rendering: ordered events (thinking + tool calls) */}
                {isAgentNative ? (
                        <AgentTimeline
                            events={message.events || []}
                            isStreaming={Boolean(isStreaming && isLatest)}
                            finalTextIdx={finalTextIdx}
                            messageId={message.messageId}
                            compactImages={knowledgeChatLayout}
                        />
                ) : (
                    <>
                        {/* Legacy :::thinking::: — render with the same "思考内容" block as the
                            agent-native timeline (Messages/ThinkingContent) so reasoning looks
                            identical across the homepage chat and the knowledge/file/article docks. */}
                        {thinkingContent && (
                            <div className="mb-3 w-full min-w-0">
                                <ThinkingContent reasoning={thinkingContent} />
                            </div>
                        )}
                        {/* Legacy :::web::: → SearchWebUrls */}
                        {webContent.length > 0 && <SearchWebUrls webs={webContent} />}
                    </>
                )}

                {queuePosition !== null && <QueueCard position={queuePosition} />}

                {/* Pre-stream "正在思考" indicator — pulsing black dot. Rendered AFTER the
                    thinking block so that once "思考内容" appears it sits below that node
                    (answer-pending), not above it. */}
                {showWaiting && (
                    <div className="flex items-center py-0.5" aria-label={localize('com_ui_ai_thinking')}>
                        <span className="inline-block w-3 h-3 rounded-full bg-black animate-pulse-scale" />
                    </div>
                )}

                {/* Main content — uses existing Markdown with citation support.
                    Rendered even when the turn carries an error, as long as a real
                    answer body streamed in: a stream that fails *after* emitting text
                    must keep its markdown + citation rendering instead of degrading to
                    raw text (which also leaks the private-use citation markers). */}
                {!showWaiting && (hasAnswerBody || !message.error) && !(message.stopped && !regularContent) && (
                    <div
                        data-testid="chat-answer"
                        className={cn(
                            "bs-mkdown message-content overflow-hidden break-words [word-break:break-all]",
                            knowledgeChatLayout
                                ? "rounded-[2px] border-0 bg-transparent px-0 py-1 text-[14px] leading-[22px] [--markdown-font-size:14px]"
                                : "rounded-[10px] bg-white border border-[#E5E6EB] px-3 py-2 text-sm"
                        )}
                    >

                        {isWaitingFirstToken ? (
                            <div className="flex items-center py-0.5" aria-label={localize('com_ui_ai_thinking')}>
                                <span className="inline-block w-3 h-3 rounded-full bg-black animate-pulse-scale" />
                            </div>
                        ) : (
                            <ClientChatMarkdown
                                content={regularContent}
                                webContent={webContent}
                                citations={message.citations}
                                messageId={message.messageId}
                                onOpenCitationPanel={onOpenCitationPanel}
                                readOnly={false}
                                renderImage={knowledgeChatLayout ? renderCompactImage : undefined}
                                renderLink={renderFileLink}
                            />
                        )}
                    </div>
                )}

                {/* Files the code interpreter left under output/ this turn. */}
                {!showWaiting && (
                    <UploadedFileList
                        files={generatedFiles}
                        conversationId={message.conversationId}
                        onPreviewFile={onPreviewFile}
                        align="start"
                    />
                )}

                {/* Error state — replaces the body when nothing streamed in, and sits
                    below it when a partial answer did. */}
                {!showWaiting && message.error && (
                    isTransientError ? (
                        // Transient upstream hiccup (rate limit / busy): calm neutral
                        // notice + Retry (re-sends the last user message via regenerate),
                        // never the red error bubble.
                        <ServiceBusyNotice
                            failureInfo={message.failureInfo}
                            desc={
                                hasAnswerBody
                                    ? errorNotice
                                    : message.errorText || localize("api_errors.12046")
                            }
                            onRetry={onRegenerate}
                        />
                    ) : hasAnswerBody ? (
                        // Cut short after a partial answer: the same one-line neutral
                        // notice as the transient case, minus Retry. The answer above
                        // is what matters; the specific reason would be noise, and
                        // the static attention mark (not the load gauge) says this
                        // one won't clear by waiting.
                        <ServiceBusyNotice failureInfo={message.failureInfo} desc={errorNotice} icon="attention" />
                    ) : (
                        // Terminal failure with no answer: the same classified card
                        // task mode uses (title + explanation per error_type, raw
                        // provider text behind "view details") instead of a red text
                        // block. With only a plain backend line to show, the card is
                        // just the title plus that line.
                        <ChatErrorCard
                            errorCode={message.errorCode}
                            failureInfo={message.failureInfo}
                            errorType={resolvedErrorType}
                            detail={message.errorDetail}
                            referenceId={message.referenceId}
                            fallbackMessage={isPlainFailure ? undefined : message.errorText || regularContent}
                            description={isPlainFailure ? plainFailureText : undefined}
                            // No per-type "建议…" line: the chat description says what to do.
                            hideHint
                            surface="chat"
                        />
                    )
                )}

                {/* F004: the user stopped the run. Neutral mark, never the error style. */}
                {!showWaiting && message.stopped && !message.error && <RunStoppedNote />}

                {/* Action buttons (only show when not streaming). Suppressed on the
                    transient busy notice — copy/feedback on a "try again" status is
                    meaningless; the notice carries its own Retry. */}
                {!isStreaming && regularContent && !isTransientError && (
                    <div className="dsh-message-actions dsh-response-actions flex flex-wrap items-center gap-1 mt-1.5 text-gray-400">
                        <CitationReferencesDrawer
                            content={regularContent}
                            webContent={webContent}
                            citations={message.citations}
                            messageId={message.messageId}
                            desktopMode={onOpenCitationPanel ? "inline-panel" : "overlay"}
                            open={onOpenCitationPanel ? activeCitationMessageId === message.messageId : undefined}
                            onOpenChange={onOpenCitationPanel ? ((nextOpen) => {
                                if (!nextOpen && activeCitationMessageId === message.messageId) {
                                    onOpenCitationPanel({
                                        messageId: message.messageId,
                                        content: regularContent,
                                        webContent,
                                        citations: message.citations,
                                        referenceItems: [],
                                    });
                                }
                            }) : undefined}
                            onDesktopOpen={onOpenCitationPanel}
                            actionButtons={
                                <>
                                    <CopyButton text={regularContent} stripHandles={stripCitationHandlesOnCopy} />
                                    {/* Feedback persists as a chatmessage row, so
                                        reuse the existing /liked + /chat/comment endpoints keyed
                                        by message_id. Hidden on the read-only share view. */}
                                    {allowFeedback && message.messageId && (
                                        <MessageFeedbackButtons
                                            liked={message.liked}
                                            onLike={(liked) => likeChatApi(message.messageId, liked)}
                                            onDislikeComment={(comment) =>
                                                disLikeCommentApi(message.messageId, comment)
                                            }
                                        />
                                    )}
                                    {/* Export is only offered where the host opts in via allowExport
                                        (the full homepage/task chat). The lightweight knowledge/file/
                                        article docks and the share view leave it off. */}
                                    {allowExport && message.conversationId && message.messageId && (
                                        <ExportSelectionButton
                                            className="dsh-message-action"
                                            chatId={message.conversationId}
                                            messageId={message.messageId}
                                        />
                                    )}
                                    <TextToSpeechButton
                                        className="dsh-message-action"
                                        messageId={message.messageId || ""}
                                        text={regularContent}
                                    />
                                </>
                            }
                        />
                        {/* Sibling paging */}
                        {siblingIdx !== undefined && siblingCount !== undefined && setSiblingIdx && (
                            <SiblingSwitch siblingIdx={siblingIdx} siblingCount={siblingCount} setSiblingIdx={setSiblingIdx} />
                        )}
                        <MessageTime message={message} />
                    </div>
                )}
            </div>
        </div>
    );
}

export default AiMessageBubble;
