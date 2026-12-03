import { readFileSync } from "node:fs"
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import AbnormalPreviewDialog from "../src/pages/LogPage/abnormalUpload/AbnormalPreviewDialog"
import {
    failureReason,
    partitionRetryableRows,
    retryBlocked,
    retryHintKey,
    terminalCauseKey,
    terminalFailureReason,
    terminalNoticeKey,
    violationRetryBlocked,
} from "../src/pages/LogPage/abnormalUpload/remark"
import type { AbnormalUploadItem } from "../src/controllers/API/abnormalUpload"

vi.mock("@/controllers/API/abnormalUpload", () => ({
    getAbnormalFilePreview: vi.fn(() => new Promise(() => undefined)),
}))

function locale(language: string) {
    return JSON.parse(readFileSync(`${process.cwd()}/public/locales/${language}/bs.json`, "utf-8"))
}

function row(status: number, remark: string): AbnormalUploadItem {
    return {
        file_id: 1,
        file_name: "sample.pdf",
        knowledge_id: 2,
        knowledge_name: "space",
        space_level: "public",
        status,
        uploader_name: "uploader",
        company_name: "",
        department_name: "",
        office_name: "",
        remark,
        update_time: "",
    }
}

describe("terminal failure category", () => {
    it.each([
        [3, { status_code: 10958, data: { reason: "encrypted" } }, "encrypted"],
        [3, { status_code: 10958, data: { reason: "damaged" } }, "damaged"],
        [3, { status_code: 10913, data: { exception: "corrupt" } }, "damaged"],
        [3, { status_code: 10914, data: { exception: "unsupported" } }, "unsupported"],
        [3, { status_code: 10953, data: { exception: "stale membership generation 2 < 3" } }, "stale"],
        [7, { reason: "sensitive_check", hits: [{ word: "secret" }] }, "violation"],
    ])("maps status %s and structured remark to %s", (status, payload, expected) => {
        expect(terminalFailureReason(status as number, JSON.stringify(payload))).toBe(expected)
    })

    it.each([
        [3, { status_code: 10953, data: { exception: "service error" } }],
        [3, { status_code: 10958, data: {} }],
        [3, { status_code: 10958, data: { reason: "unknown" } }],
        [6, { status_code: 10915 }],
        [7, { reason: "other" }],
        [2, { status_code: 10958, data: { reason: "encrypted" } }],
    ])("keeps non-terminal input %s unclassified", (status, payload) => {
        expect(terminalFailureReason(status as number, JSON.stringify(payload))).toBeNull()
    })

    it("ignores empty, malformed and text-only remarks", () => {
        expect(terminalFailureReason(3, "")).toBeNull()
        expect(terminalFailureReason(3, "not-json")).toBeNull()
        expect(terminalFailureReason(3, JSON.stringify({ status_code: 10958, data: { reason: "encrypted" } }))).toBe("encrypted")
    })

    it("selects the notice and cause keys from the category", () => {
        expect(terminalNoticeKey("violation")).toBe("log.abnormalNoticeViolation")
        expect(terminalNoticeKey("stale")).toBe("log.abnormalNoticeStale")
        expect(terminalNoticeKey("encrypted")).toBe("log.abnormalNoticeUnparseable")
        expect(terminalCauseKey("encrypted")).toBe("log.abnormalCauseEncrypted")
        expect(terminalCauseKey("damaged")).toBe("log.abnormalCauseDamaged")
        expect(terminalCauseKey("unsupported")).toBe("log.abnormalCauseUnsupported")
        expect(terminalCauseKey("stale")).toBe("log.abnormalCauseStale")
        expect(terminalCauseKey("violation")).toBeNull()
    })
})

describe("violation retry partition", () => {
    it("removes violation rows from single and batch retry eligibility", () => {
        expect(violationRetryBlocked(7)).toBe(true)
        expect(violationRetryBlocked(3)).toBe(false)
        expect(violationRetryBlocked(6)).toBe(false)

        const result = partitionRetryableRows([
            { status: 3, id: "failed" },
            { status: 7, id: "violation" },
            { status: 6, id: "timeout" },
        ])
        expect(result.retryable.map((item) => item.id)).toEqual(["failed", "timeout"])
        expect(result.skipped).toBe(1)
    })

    it("skips a stale membership record and still retries other failures", () => {
        const remark = JSON.stringify({
            status_code: 10953,
            data: { exception: "[routing_version_mismatch] stale membership generation 2 < current 3" },
        })
        expect(retryBlocked(3, remark)).toBe(true)
        expect(retryBlocked(3, "connection error")).toBe(false)
        const result = partitionRetryableRows([
            { status: 3, id: "failed", remark: "connection error" },
            { status: 3, id: "stale", remark },
            { status: 7, id: "violation" },
        ])
        expect(result.retryable.map((item) => item.id)).toEqual(["failed"])
        expect(result.skipped).toBe(2)
    })

    it("reports an all-violation selection as fully skipped", () => {
        const result = partitionRetryableRows([{ status: 7 }, { status: 7 }])
        expect(result.retryable).toEqual([])
        expect(result.skipped).toBe(2)
    })

    it("selects the retry hover hint for blocked records", () => {
        expect(retryHintKey(7, JSON.stringify({ reason: "sensitive_check" }))).toBe("log.abnormalRetryHintViolation")
        expect(retryHintKey(7, "", true)).toBe("log.abnormalRetryHintViolationExempt")
        const stale = JSON.stringify({ status_code: 10953, data: { exception: "stale membership generation 2 < 3" } })
        expect(retryHintKey(3, stale)).toBe("log.abnormalRetryHintStale")
        expect(retryHintKey(3, stale, true)).toBe("log.abnormalRetryHintStaleExempt")
        expect(retryHintKey(3, "connection error")).toBeNull()
        expect(retryHintKey(6, "")).toBeNull()
    })

    it("does not tell auditors to retry a violation", () => {
        const reason = failureReason(7, JSON.stringify({ reason: "sensitive_check", hits: [{ word: "secret" }] }))
        expect(reason).toContain("secret")
        expect(reason).not.toContain("重试")
        expect(reason).toContain("请上传合规文档")
    })

    it("does not promise deletion for historical exempt records", () => {
        expect(failureReason(3, JSON.stringify({ status_code: 10958, data: { reason: "encrypted" } }), true)).toBe(
            "此文件因加密，无法解析，请上传合规文档。",
        )
        expect(failureReason(3, JSON.stringify({ status_code: 10953, data: { exception: "stale membership generation 2 < 3" } }), true)).toBe(
            "此文件因归属已更新，无法重新解析，请上传合规文档。",
        )
    })

    it("shows the saved failure in short Chinese", () => {
        const stale = JSON.stringify({
            status_code: 10953,
            status_message: "File parsing failed: {exception}",
            data: { exception: "[routing_version_mismatch] stale membership generation 2 < current 3" },
        })
        expect(failureReason(3, stale)).toBe(
            "此文件因归属已更新，无法重新解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
        )
        expect(failureReason(3, JSON.stringify({ data: { exception: "connection error" } }))).toBe("服务连接失败，请稍后重新解析。")
        expect(failureReason(3, JSON.stringify({ data: { exception: "Read timed out" } }))).toBe("解析超时，请稍后重新解析。")
        expect(failureReason(6, "")).toBe("解析超时，请稍后重新解析。")
        expect(failureReason(3, JSON.stringify({ data: { exception: "KeyError: chunk" } }))).toBe("解析失败，请稍后重新解析。")
        expect(failureReason(3, JSON.stringify({ status_message: "页码超出范围" }))).toBe("页码超出范围")
        expect(failureReason(3, JSON.stringify({ status_code: 10958, data: { reason: "encrypted" } }))).toBe(
            "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
        )
    })
})

describe("abnormal preview notice", () => {
    it("shows the unparseable notice for encrypted records", () => {
        render(<AbnormalPreviewDialog
            row={row(3, JSON.stringify({ status_code: 10958, data: { reason: "encrypted" } }))}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.getByRole("alert")).toHaveTextContent("log.abnormalNoticeUnparseable")
    })

    it("shows the violation notice for structured violation records", () => {
        render(<AbnormalPreviewDialog
            row={row(7, JSON.stringify({ reason: "sensitive_check", hits: [{ word: "secret" }] }))}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.getByRole("alert")).toHaveTextContent("log.abnormalNoticeViolation")
        expect(screen.getByRole("alert")).not.toHaveTextContent("secret")
    })

    it("shows the stale membership notice", () => {
        render(<AbnormalPreviewDialog
            row={row(3, JSON.stringify({ status_code: 10953, data: { exception: "stale membership generation 2 < 3" } }))}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.getByRole("alert")).toHaveTextContent("log.abnormalNoticeStale")
    })

    it("does not promise deletion in the dialog for historical exempt records", () => {
        render(<AbnormalPreviewDialog
            row={{ ...row(3, JSON.stringify({ status_code: 10958, data: { reason: "encrypted" } })), auto_delete_exempt: true }}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    })

    it("does not show a notice for generic failures or unclassified history", () => {
        render(<AbnormalPreviewDialog
            row={row(3, JSON.stringify({ status_code: 10953, data: { exception: "service error" } }))}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    })
})

describe("terminal notice locale text", () => {
    it("keeps the zh-Hans template verbatim", () => {
        const log = locale("zh-Hans").log
        expect(log.abnormalNoticeUnparseable).toBe("此文件因{{reason}}，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。")
        expect(log.abnormalNoticeViolation).toBe("此文件因内容违规，无法使用。平台将于1个工作日后自动删除文件，请上传合规文档。")
        expect(log.abnormalNoticeStale).toBe("此文件因归属已更新，无法重新解析。平台将于1个工作日后自动删除文件，请上传合规文档。")
        expect(log.abnormalCauseEncrypted).toBe("加密")
        expect(log.abnormalCauseDamaged).toBe("文件结构损坏")
        expect(log.abnormalCauseUnsupported).toBe("当前格式不支持")
        expect(log.abnormalCauseStale).toBe("归属已更新")
        expect(log.abnormalRetryHintViolation).toBe("此文件因内容违规，无法使用。平台将于1个工作日后自动删除文件，请上传符合要求的文档。")
        expect(log.abnormalRetryHintStale).toBe("此文件因归属已更新，无法重新解析。平台将于1个工作日后自动删除文件，请上传符合要求的文档。")
        expect(log.abnormalRetryHintViolationExempt).toBe("此文件因内容违规，无法使用，请上传符合要求的文档。")
        expect(log.abnormalRetryHintStaleExempt).toBe("此文件因归属已更新，无法重新解析，请上传符合要求的文档。")
    })

    it.each(["en-US", "ja"])("provides every new key in %s", (language) => {
        const log = locale(language).log
        for (const key of [
            "abnormalNoticeUnparseable",
            "abnormalNoticeViolation",
            "abnormalNoticeStale",
            "abnormalCauseEncrypted",
            "abnormalCauseDamaged",
            "abnormalCauseUnsupported",
            "abnormalCauseStale",
            "abnormalRetryHintViolation",
            "abnormalRetryHintStale",
            "abnormalRetryHintViolationExempt",
            "abnormalRetryHintStaleExempt",
            "abnormalViolationRetryDisabled",
            "abnormalStaleMembershipRetryDisabled",
            "abnormalBatchRetryAllBlocked",
            "abnormalBatchRetryDoneWithSkipped",
            "abnormalBatchRetryPartialWithSkipped",
            "abnormalBatchRetryAllViolation",
        ]) {
            expect(log[key], `${language}.${key}`).toBeTruthy()
        }
    })
})
