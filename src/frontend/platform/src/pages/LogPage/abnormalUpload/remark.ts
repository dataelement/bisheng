/** 失败原因展示，与门户异常文件列表同一套备注解析。 */

export const VIOLATION_STATUS = 7

export type TerminalFailureReason = "encrypted" | "damaged" | "unsupported" | "violation"

export function violationRetryBlocked(status: number): boolean {
    return status === VIOLATION_STATUS
}

export function partitionRetryableRows<T extends { status: number }>(rows: T[]): { retryable: T[]; skipped: number } {
    const retryable = rows.filter((row) => !violationRetryBlocked(row.status))
    return { retryable, skipped: rows.length - retryable.length }
}

const CAUSE_KEYS = {
    encrypted: "log.abnormalCauseEncrypted",
    damaged: "log.abnormalCauseDamaged",
    unsupported: "log.abnormalCauseUnsupported",
} as const

export function terminalNoticeKey(reason: TerminalFailureReason): string {
    return reason === "violation" ? "log.abnormalNoticeViolation" : "log.abnormalNoticeUnparseable"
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
    let parsed: RemarkPayload
    try {
        parsed = JSON.parse(trimmed) as RemarkPayload
    } catch {
        return null
    }
    if (status === 7) return parsed.reason === "sensitive_check" ? "violation" : null
    if (status !== 3) return null
    const code = Number(parsed.status_code)
    if (code === 10958) {
        const reason = parsed.data?.reason
        return reason === "encrypted" || reason === "damaged" ? reason : null
    }
    if (code === 10913) return "damaged"
    if (code === 10914) return "unsupported"
    return null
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

export function failureReason(status: number, remark: string): string {
    if (status === 6) return readRemarkMessage(remark) || "解析超时"
    if (status === 7) return readRemarkMessage(remark) || "您上传的文件包含违规内容，请上传合规文档"
    return readRemarkMessage(remark) || "解析失败"
}
