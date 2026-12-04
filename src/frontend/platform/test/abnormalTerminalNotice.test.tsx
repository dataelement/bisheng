import { readFileSync } from "node:fs"
import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import AbnormalPreviewDialog from "../src/pages/LogPage/abnormalUpload/AbnormalPreviewDialog"
import type { AbnormalUploadItem } from "../src/controllers/API/abnormalUpload"

vi.mock("@/controllers/API/abnormalUpload", () => ({
    getAbnormalFilePreview: vi.fn(() => new Promise(() => undefined)),
}))

function locale(language: string) {
    return JSON.parse(readFileSync(`${process.cwd()}/public/locales/${language}/bs.json`, "utf-8"))
}

function row(overrides: Partial<AbnormalUploadItem> = {}): AbnormalUploadItem {
    return {
        file_id: 1,
        file_name: "sample.pdf",
        knowledge_id: 2,
        knowledge_name: "space",
        space_level: "public",
        status: 3,
        uploader_name: "uploader",
        company_name: "",
        department_name: "",
        office_name: "",
        remark: "",
        failure_reason: "",
        error_message: "",
        retryable: true,
        update_time: "",
        ...overrides,
    }
}

describe("abnormal preview notice", () => {
    it("shows the failure reason and the original error returned by the api", () => {
        render(<AbnormalPreviewDialog
            row={row({
                failure_reason: "解析服务报错。",
                error_message: "MinerU returned invalid response",
                retryable: true,
            })}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.getByRole("alert")).toHaveTextContent("解析服务报错。")
        expect(screen.getByRole("alert")).toHaveTextContent("MinerU returned invalid response")
    })

    it("shows a blocked reason without requiring the page to parse remark", () => {
        render(<AbnormalPreviewDialog
            row={row({
                failure_reason: "此文件因加密，无法解析。平台将于1个工作日后自动删除文件，请上传合规文档。",
                retryable: false,
            })}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.getByRole("alert")).toHaveTextContent("此文件因加密")
    })

    it("does not show a notice when the api has no reason text", () => {
        render(<AbnormalPreviewDialog
            row={row()}
            trigger={document.createElement("button")}
            onClose={() => undefined}
        />)
        expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    })
})

describe("terminal notice locale text", () => {
    it("names the error message column in Chinese", () => {
        expect(locale("zh-Hans").log.abnormalErrorMessage).toBe("错误信息")
    })

    it.each(["en-US", "ja"])("provides every notice key in %s", (language) => {
        const log = locale(language).log
        for (const key of [
            "abnormalErrorMessage",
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
