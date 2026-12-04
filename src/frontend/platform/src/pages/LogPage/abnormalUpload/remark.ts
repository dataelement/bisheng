/** 失败原因展示，与门户异常文件列表同一套备注解析。 */

export const VIOLATION_STATUS = 7

export type TerminalFailureReason = "encrypted" | "damaged" | "unsupported" | "violation" | "stale"

const CONNECTION_REASON = "服务连接失败，请稍后重新解析。"
const TIMEOUT_REASON = "解析超时，请稍后重新解析。"
const STALE_MEMBERSHIP_REASON = "此文件因归属已更新，无法重新解析。平台将于1个工作日后自动删除文件，请上传合规文档。"
const GENERIC_REASON = "解析失败，请稍后重新解析。"
const TERMINAL_LIST_REASON = {
    encrypted: "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
    damaged: "此文件因文件结构损坏，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
    unsupported: "此文件因当前格式不支持，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
} as const

const TERMINAL_LIST_REASON_EXEMPT = {
    encrypted: "此文件因加密，无法解析，请上传合规文档。",
    damaged: "此文件因文件结构损坏，无法解析，请上传合规文档。",
    unsupported: "此文件因当前格式不支持，无法解析，请上传合规文档。",
} as const

const STALE_MEMBERSHIP_REASON_EXEMPT = "此文件因归属已更新，无法重新解析，请上传合规文档。"

export function violationRetryBlocked(status: number): boolean {
    return status === VIOLATION_STATUS
}

export function staleMembershipBlocked(remark: string): boolean {
    return /stale membership generation/i.test(savedFailureText(remark))
}

export function retryBlocked(status: number, remark = ""): boolean {
    return violationRetryBlocked(status) || staleMembershipBlocked(remark)
}

export function partitionRetryableRows<T extends { status: number; remark?: string }>(rows: T[]): { retryable: T[]; skipped: number } {
    const retryable = rows.filter((row) => !retryBlocked(row.status, row.remark || ""))
    return { retryable, skipped: rows.length - retryable.length }
}

export function retryHintKey(status: number, remark: string, autoDeleteExempt = false): string | null {
    if (violationRetryBlocked(status)) {
        return autoDeleteExempt ? "log.abnormalRetryHintViolationExempt" : "log.abnormalRetryHintViolation"
    }
    if (staleMembershipBlocked(remark)) {
        return autoDeleteExempt ? "log.abnormalRetryHintStaleExempt" : "log.abnormalRetryHintStale"
    }
    return null
}

const CAUSE_KEYS = {
    encrypted: "log.abnormalCauseEncrypted",
    damaged: "log.abnormalCauseDamaged",
    unsupported: "log.abnormalCauseUnsupported",
    stale: "log.abnormalCauseStale",
} as const

export function terminalNoticeKey(reason: TerminalFailureReason): string {
    if (reason === "violation") return "log.abnormalNoticeViolation"
    if (reason === "stale") return "log.abnormalNoticeStale"
    return "log.abnormalNoticeUnparseable"
}

export function terminalCauseKey(reason: TerminalFailureReason): string | null {
    return reason === "violation" ? null : CAUSE_KEYS[reason]
}

interface RemarkPayload {
    status_code?: number
    reason?: string
    data?: { reason?: string }
}

/** Derive a terminal category from structured failure codes only. */
export function terminalFailureReason(status: number, remark: string): TerminalFailureReason | null {
    const trimmed = (remark || "").trim()
    if (!trimmed) return null
    if (status === 7) {
        try {
            const parsed = JSON.parse(trimmed) as RemarkPayload
            return parsed.reason === "sensitive_check" ? "violation" : null
        } catch {
            return null
        }
    }
    if (status !== 3) return null
    if (staleMembershipBlocked(trimmed)) return "stale"
    let parsed: RemarkPayload
    try {
        parsed = JSON.parse(trimmed) as RemarkPayload
    } catch {
        return null
    }
    const code = Number(parsed.status_code)
    if (code === 10958) {
        const reason = parsed.data?.reason
        return reason === "encrypted" || reason === "damaged" ? reason : null
    }
    if (code === 10913) return "damaged"
    if (code === 10914) return "unsupported"
    return null
}

function savedFailureText(remark: string): string {
    const trimmed = (remark || "").trim()
    if (!trimmed) return ""
    try {
        const parsed = JSON.parse(trimmed) as {
            status_message?: string
            exception?: string
            message?: string
            data?: { exception?: string; reason?: string }
        }
        return [parsed.data?.exception, parsed.data?.reason, parsed.exception, parsed.message, parsed.status_message]
            .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
            .join(" ")
    } catch {
        return trimmed
    }
}

function readableChinese(text: string): string | null {
    const trimmed = text.trim()
    if (!trimmed || !/[\u4e00-\u9fff]/.test(trimmed) || trimmed.length > 80 || /[a-zA-Z]{8,}/.test(trimmed)) return null
    return trimmed
}

function readRemarkMessage(remark: string): string {
    const trimmed = remark.trim()
    if (!trimmed) return ""
    try {
        const parsed = JSON.parse(trimmed) as {
            reason?: string
            hits?: Array<{ word?: string }>
            status_message?: string
            exception?: string
            message?: string
            data?: { exception?: string }
        }
        if (parsed.reason === "sensitive_check") {
            const words = (parsed.hits || [])
                .map((hit) => (hit.word || "").trim())
                .filter((word, index, all) => word && all.indexOf(word) === index)
            if (!words.length) return "您上传的文件包含违规内容，请上传合规文档"
            return `您上传的文件包含违规内容：{${words.join(",")}}，请上传合规文档`
        }
        const nested = parsed.data?.exception || parsed.exception || parsed.message || parsed.status_message
        return typeof nested === "string" ? nested.trim() : trimmed
    } catch {
        return trimmed
    }
}

export function failureReason(status: number, remark: string, autoDeleteExempt = false): string {
    if (status === 7) return readRemarkMessage(remark) || "您上传的文件包含违规内容，请上传合规文档"
    const terminal = terminalFailureReason(status, remark)
    if (terminal === "encrypted" || terminal === "damaged" || terminal === "unsupported") {
        return autoDeleteExempt ? TERMINAL_LIST_REASON_EXEMPT[terminal] : TERMINAL_LIST_REASON[terminal]
    }
    const saved = savedFailureText(remark)
    if (staleMembershipBlocked(remark)) {
        return autoDeleteExempt ? STALE_MEMBERSHIP_REASON_EXEMPT : STALE_MEMBERSHIP_REASON
    }
    if (status === 6 || /timeout|timed out|time-out/i.test(saved)) return TIMEOUT_REASON
    if (/connection error|connectionerror|connecterror|connection refused|connection reset|failed to establish a new connection|name or service not known|temporary failure in name resolution|network is unreachable|max retries exceeded/i.test(saved)) {
        return CONNECTION_REASON
    }
    return readableChinese(saved) || GENERIC_REASON
}
