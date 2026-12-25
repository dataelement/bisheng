/**
 * Friendly, classified failure card for a chat turn (灵思LLM容错与失败态友好交互).
 *
 * Replaces the old red box that dumped the raw provider error (e.g. an English
 * aliyun "inappropriate content" message + a doc URL) on end users. The backend
 * ships a stable `error_type` (content_filter / quota_exhausted / network_timeout
 * …) on the failure event; this card renders a localized title + explanation +
 * actionable hint per type, and keeps the raw provider text behind a "view
 * details" disclosure.
 *
 * Shared by task mode (Linsight execution flow) and daily-mode chat, so both
 * surfaces read identically. The `com_linsight_error_*` key prefix predates the
 * move and is kept — renaming ~20 keys across three locales would change nothing
 * a user sees.
 */
import { ErrorDetailDisclosure, FailureInfoDetails } from '~/components/FailureInfoDetails';
import { parseFailureInfo, localizedBusinessFailure } from '~/utils/failureInfo';
import { Outlined } from 'bisheng-icons';
import { useLocalize } from '~/hooks';
import { ServiceBusyNotice } from '~/components/ServiceBusyNotice';

interface ChatErrorCardProps {
    failureInfo?: unknown;
    errorCode?: number;
    /** stable classification from the backend (error_message event / SSE error `data.error_type`) */
    errorType?: string;
    /** redacted exception text for the "view details" disclosure */
    detail?: string;
    /** support reference when the failure has no dependency failure_id */
    referenceId?: string;
    /** legacy/raw error string — fallback when `detail` is absent */
    fallbackMessage?: string;
    /** transient (retryable) errors only: re-run the turn. Wired on a stored
        deep-research turn via TaskTurnRetryContext and on daily chat via
        regenerate; omitted on /linsight and share views. */
    onRetry?: () => void;
    /** disables the retry button + spins its icon while a retry is in flight */
    retrying?: boolean;
    /** Replaces the per-type description on the failure card. Daily chat uses it
        when a stream fails *after* emitting an answer: the specific reason is noise,
        what matters is that the reply above is cut short. */
    description?: string;
    /** Drops the per-type "建议…" line. Daily chat sets it when the card carries a
        plain backend message as its description — a hint would just repeat it. */
    hideHint?: boolean;
    /** `chat`: the card stands for a direct answer of the chat (not a deep-research
        task). An unclassified failure reads "the reply failed", and the types in
        `CHAT_DESC_TYPES` use a description that also says what to do, because the
        chat hides the hint line. */
    surface?: 'chat';
}

// error_type values that have their own localized copy; anything else (or a
// missing type from an older backend) falls back to the generic `unknown` set.
const KNOWN_TYPES = new Set([
    'content_filter',
    'quota_exhausted',
    // The user's own monthly credits on this platform (client module) are used
    // up — the remedy is the admin's credit settings, not the provider account.
    'credit_exhausted',
    'rate_limit',
    'service_unavailable',
    'network_timeout',
    'auth_error',
    // The content no longer fits the model's context window (F087). Terminal: a
    // retry would send the same content again.
    'context_overflow',
    // Task mode only: condensing earlier steps into a summary failed (F087).
    'context_compress_failed',
    // Task mode only: the model spent its whole output budget (usually on
    // reasoning) without a tool call or an answer, even after one retry.
    'output_truncated',
    // Attachment parsing (OCR / ETL) — daily-mode chat only.
    'file_parse_busy',
    'file_parse_failed',
    // Daily-mode counterpart of `unknown`: same card, wording that says "reply"
    // rather than "task" so a chat turn doesn't get task-mode phrasing.
    'chat_unknown',
]);

// Types with a chat description (`com_linsight_error_desc_chat_<type>`): what
// happened to the reply and what the user can do, without task wording.
const CHAT_DESC_TYPES = new Set([
    'content_filter',
    'quota_exhausted',
    'credit_exhausted',
    'auth_error',
    'context_overflow',
    'context_compress_failed',
    'output_truncated',
]);

/** The copy key of a failure type. On the chat surface a type without its own
    copy (`unknown`, `lease_expired`, a type of a newer backend) is `chat_unknown`. */
export function errorCopyKey(errorType?: string, surface?: 'chat'): string {
    const key = errorType && KNOWN_TYPES.has(errorType) ? errorType : 'unknown';
    return surface === 'chat' && key === 'unknown' ? 'chat_unknown' : key;
}

// Transient upstream hiccups (throttling / timeout / 5xx) recover on their own, so
// they get the calm neutral ServiceBusyNotice (+ optional retry) rather than the red
// failure card — a rate limit is the model vendor's availability blip, not a fault.
// Mirrors the classifier's RETRYABLE bucket.
//
// `file_parse_busy` is deliberately NOT here despite being recoverable: the turn is
// already lost (the attachment never made it into the prompt), so a Retry button
// would re-run against the same throttled service. It keeps its own "busy" wording
// but renders as the red card, and the user re-sends from the input box.
const TRANSIENT_TYPES = new Set([
    'rate_limit',
    'network_timeout',
    'service_unavailable',
]);

/** Would this failure render as the calm busy notice rather than the red card?
    Callers use it to decide whether to offer Retry and to suppress copy/feedback
    actions on a "try again" status. */
export function isTransientErrorType(errorType?: string): boolean {
    return !!errorType && TRANSIENT_TYPES.has(errorType);
}

export function ChatErrorCard({
    errorType,
    failureInfo,
    errorCode,
    detail,
    fallbackMessage,
    referenceId,
    onRetry,
    retrying,
    description,
    hideHint,
    surface,
}: ChatErrorCardProps) {
    const localize = useLocalize();
    const parsed = parseFailureInfo(failureInfo);
    const privacy = errorCode === 10815 || errorCode === 10816 || parsed?.category === 'privacy';
    // Older records can attribute a privacy block to the model provider.
    const failure = privacy && parsed
        ? { ...parsed, category: 'privacy' as const, service: undefined, service_name: undefined, operation: undefined }
        : parsed;
    const blocked = errorCode === 10816 || (errorCode !== 10815 && !!failure?.rule_kinds);
    // Preserve the release line's actionable credit/context feedback.
    const serviceFailure = ['credit_exhausted', 'context_overflow', 'context_compress_failed'].includes(errorType ?? '')
        ? undefined : failure;

    const key = errorCopyKey(errorType, surface);
    const descKey = surface === 'chat' && CHAT_DESC_TYPES.has(key) ? `chat_${key}` : key;
    let title: string;
    if (privacy) {
        const message = blocked
            ? (failure?.rule_kinds ? localize('api_errors.10816', { kinds: failure.rule_kinds }) : localize('api_errors.privacy_blocked'))
            : localize('api_errors.10815');
        title = localize('api_errors.failure_privacy_title', { message });
    } else {
        title = serviceFailure ? localize(`api_errors.failure_${serviceFailure.category}`) : localize(`com_linsight_error_title_${key}`);
    }
    // Used-up credits are an expected state with their own copy (ask an administrator,
    // reset date). The generic error-code line must not replace it, and the raw
    // exception names nothing the user can act on.
    const creditExhausted = key === 'credit_exhausted';
    const businessDesc = creditExhausted ? undefined : localizedBusinessFailure(errorCode, localize) ?? description;
    const desc = privacy || serviceFailure ? undefined : businessDesc ?? localize(`com_linsight_error_desc_${descKey}`);
    const hint = privacy || serviceFailure || hideHint ? '' : localize(`com_linsight_error_hint_${key}`);
    const rawDetail = privacy || creditExhausted ? '' : detail || fallbackMessage || '';

    // Transient → calm neutral notice (with retry where the surface wires it).
    if (!privacy && TRANSIENT_TYPES.has(key)) {
        const isRateLimit = key === 'rate_limit';
        return (
            <ServiceBusyNotice
                title={title}
                desc={desc}
                // The animated gauge is reserved for the rate-limit (service
                // load) family; timeout / unavailable are outages, so they get
                // the static gray attention mark.
                icon={isRateLimit ? 'gauge' : 'attention'}
                failureInfo={failure}
                referenceId={referenceId}
                detail={isRateLimit ? undefined : rawDetail}
                onRetry={onRetry}
                retrying={retrying}
            />
        );
    }

    // Terminal / unknown → the informative failure card. Same neutral surface
    // and text ramp as ServiceBusyNotice — the warning-orange is confined to
    // the icon, so a wall of failed turns doesn't read as a wall of color.
    return (
        <div role={privacy ? 'alert' : undefined} className="my-2 rounded-2xl border border-border bg-bg-page p-4 text-sm">
            <div className="flex items-start gap-2.5">
                <Outlined.Attention size={16} className="mt-0.5 shrink-0 text-warning" />
                <div className="min-w-0 flex-1">
                    <div className="font-medium text-text-2">{title}</div>
                    {desc && <p className="mt-1 whitespace-pre-wrap break-words leading-relaxed text-text-3">{desc}</p>}
                    {hint && <p className="mt-1.5 leading-relaxed text-text-3">{hint}</p>}

                    <FailureInfoDetails failureInfo={failure} referenceId={referenceId} detail={rawDetail} />
                    {!failure && <ErrorDetailDisclosure detail={rawDetail} />}
                </div>
            </div>
        </div>
    );
}
