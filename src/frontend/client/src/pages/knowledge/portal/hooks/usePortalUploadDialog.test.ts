import { act, renderHook, waitFor } from "@testing-library/react";
import {
    FileStatus,
    FileType,
    addFilesApi,
    checkSensitiveWordsApi,
    createFolderApi,
    getKnowledgeParseQueuePositionsApi,
    getSimilarCandidatesApi,
    getSpaceTagsApi,
    listKnowledgeFolders,
    recommendUploadFoldersApi,
    retryDuplicateFilesApi,
    uploadFileToServerApi,
} from "~/api/knowledge";
import { usePortalUploadDialog } from "./usePortalUploadDialog";

jest.mock("~/api/knowledge", () => ({
    FileStatus: {
        SUCCESS: "success",
        FAILED: "failed",
        WAITING: "waiting",
    },
    FileType: {
        MD: "md",
        PDF: "pdf",
    },
    addFilesApi: jest.fn(),
    checkSensitiveWordsApi: jest.fn(),
    createFolderApi: jest.fn(),
    getKnowledgeParseQueuePositionsApi: jest.fn(),
    getSimilarCandidatesApi: jest.fn(),
    getSpaceTagsApi: jest.fn(),
    linkAsNewVersionApi: jest.fn(),
    listKnowledgeFolders: jest.fn(),
    recommendUploadFoldersApi: jest.fn(),
    retryDuplicateFilesApi: jest.fn(),
    uploadFileToServerApi: jest.fn(),
}));

const activeSpace = {
    id: "space-1",
    name: "个人知识库",
};

const makeFile = (overrides: Record<string, any> = {}) => ({
    id: "file-1",
    name: "文档.pdf",
    type: FileType.PDF,
    status: FileStatus.WAITING,
    tags: [],
    path: "文档.pdf",
    parentId: undefined,
    spaceId: "space-1",
    createdAt: "2026-05-31T00:00:00Z",
    updatedAt: "2026-05-31T00:00:00Z",
    ...overrides,
});

function renderUploadDialogHook(overrides: Record<string, any> = {}) {
    const params = {
        activeSpace: activeSpace as any,
        setActiveSpace: jest.fn(),
        uploadTargetSpace: activeSpace as any,
        canUploadInPortal: true,
        currentFolderId: undefined,
        currentFolderNode: null,
        currentPath: [],
        statusFilterNumbers: [],
        businessDomainOptions: [{ code: "PP", name: "生产" }],
        reloadFiles: jest.fn().mockResolvedValue(undefined),
        showToast: jest.fn(),
        ...overrides,
    };
    const hook = renderHook(() => usePortalUploadDialog(params));
    return { hook, params };
}

describe("usePortalUploadDialog", () => {
    beforeEach(() => {
        jest.clearAllMocks();
        jest.mocked(uploadFileToServerApi).mockResolvedValue({ file_path: "/tmp/uploaded.pdf" } as any);
        jest.mocked(checkSensitiveWordsApi).mockResolvedValue({
            has_violation: false,
            violated_texts: [],
        } as any);
        jest.mocked(getSimilarCandidatesApi).mockResolvedValue([] as any);
        jest.mocked(getSpaceTagsApi).mockResolvedValue([] as any);
        jest.mocked(listKnowledgeFolders).mockResolvedValue({ items: [], total: 0 } as any);
        jest.mocked(createFolderApi).mockResolvedValue({ id: 1, name: "研发资料" } as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockResolvedValue({
            items: [],
            activeCount: 0,
            waitingCount: 0,
            approximate: true,
            asOf: "2026-08-09T00:00:00Z",
        });
        jest.mocked(recommendUploadFoldersApi).mockResolvedValue({ items: [] } as any);
    });

    test("a content check request failure stops the whole batch without a success notification", async () => {
        const file = Object.assign(new File(["body"], "notes.txt"), { text: async () => "body" });
        const other = new File(["pdf"], "other.pdf");
        const onUploaded = jest.fn();
        const { hook, params } = renderUploadDialogHook({ onUploaded });
        jest.mocked(checkSensitiveWordsApi)
            .mockResolvedValueOnce({ has_violation: false, violated_texts: [] })
            .mockRejectedValueOnce(new Error("checker unavailable"));

        act(() => { hook.result.current.handleAddUploadFiles([file, other]); });
        await act(async () => { await hook.result.current.handleUploadNext(); });

        expect(checkSensitiveWordsApi).toHaveBeenCalledWith(activeSpace.id, ["body"]);
        expect(uploadFileToServerApi).not.toHaveBeenCalled();
        expect(addFilesApi).not.toHaveBeenCalled();
        expect(onUploaded).not.toHaveBeenCalled();
        expect(params.showToast.mock.calls).toEqual([[{ message: "checker unavailable", severity: "error" }]]);
        expect(hook.result.current.sensitiveWordFiles).toEqual([]);
        expect(hook.result.current.uploadFiles.map((item) => item.file)).toEqual([file, other]);
        expect(hook.result.current.uploadSubmitting).toBe(false);
    });

    test("an unreadable local file remains eligible while confirmed content violations are skipped", async () => {
        const unreadable = Object.assign(new File([""], "local.txt"), {
            text: async () => { throw new Error("local read failed"); },
        });
        const flagged = Object.assign(new File(["hit"], "flagged.md"), { text: async () => "hit" });
        jest.mocked(checkSensitiveWordsApi)
            .mockResolvedValueOnce({ has_violation: false, violated_texts: [] })
            .mockResolvedValueOnce({ has_violation: true, violated_texts: ["hit"] });
        jest.mocked(addFilesApi).mockResolvedValue([makeFile({ id: "201", name: unreadable.name })]);
        const { hook } = renderUploadDialogHook();
        act(() => { hook.result.current.handleAddUploadFiles([unreadable, flagged]); });
        await act(async () => { await hook.result.current.handleUploadNext(); });

        expect(jest.mocked(checkSensitiveWordsApi).mock.calls).toEqual([
            [activeSpace.id, [unreadable.name, flagged.name]], [activeSpace.id, ["hit"]],
        ]);
        expect(jest.mocked(uploadFileToServerApi).mock.calls).toEqual([[activeSpace.id, unreadable]]);
        expect(addFilesApi).toHaveBeenCalledTimes(1);
        expect(hook.result.current.sensitiveWordFiles).toEqual([flagged.name]);
    });

    test("replaces upload success with one aggregate queue position toast", async () => {
        jest.mocked(addFilesApi).mockResolvedValue([
            makeFile({ id: "201", name: "一.pdf" }),
            makeFile({ id: "202", name: "二.pdf" }),
        ] as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockResolvedValue({
            items: [
                { fileId: 201, state: "queued", aheadWaitingCount: 7 },
                { fileId: 202, state: "queued", aheadWaitingCount: 9 },
            ],
            activeCount: 1,
            waitingCount: 20,
            approximate: true,
            asOf: "2026-08-09T00:00:00Z",
        });
        const { hook, params } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleAddUploadFiles([
                new File(["one"], "一.pdf", { type: "application/pdf" }),
                new File(["two"], "二.pdf", { type: "application/pdf" }),
            ]);
        });
        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(getKnowledgeParseQueuePositionsApi).toHaveBeenCalledWith("space-1", [201, 202]);
        expect(params.showToast).toHaveBeenCalledTimes(1);
        expect(params.showToast).toHaveBeenCalledWith({
            message: "上传成功，2 个文件已进入队列，最前第 8/20 名",
            severity: "success",
        });
    });

    test.each([
        ["no tasks ahead", () => Promise.resolve({
            items: [{ fileId: 203, state: "queued", aheadWaitingCount: 0 }],
            activeCount: 0,
            waitingCount: 1,
            approximate: true,
            asOf: "2026-08-09T00:00:00Z",
        })],
        ["queue lookup fails", () => Promise.reject(new Error("redis unavailable"))],
    ])("keeps the original success toast when %s", async (_caseName, queueResult) => {
        jest.mocked(addFilesApi).mockResolvedValue([
            makeFile({ id: "203", name: "三.pdf" }),
        ] as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockImplementation(() => queueResult() as any);
        const { hook, params } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleAddUploadFiles([
                new File(["three"], "三.pdf", { type: "application/pdf" }),
            ]);
        });
        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(params.showToast).toHaveBeenCalledWith({
            message: "上传成功",
            severity: "success",
        });
    });

    test("separates duplicate files from review rows when upload contains mixed results", async () => {
        const duplicateFile = makeFile({
            id: "101",
            name: "重复.pdf",
            status: FileStatus.FAILED,
            oldFileLevelPath: "/制度库",
        }) as any;
        duplicateFile._raw = { id: "101", file_name: "重复.pdf" };
        const waitingFile = makeFile({
            id: "102",
            name: "新增.pdf",
            status: FileStatus.WAITING,
        });
        jest.mocked(addFilesApi).mockResolvedValue([duplicateFile, waitingFile] as any);
        const reloadFiles = jest.fn().mockResolvedValue(undefined);
        const onUploaded = jest.fn();

        const { hook, params } = renderUploadDialogHook({ reloadFiles, onUploaded });

        act(() => {
            hook.result.current.handleOpenUploadDialog();
            (hook.result.current as any).handleSelectFileCategory?.("RPT");
            hook.result.current.handleAddUploadFiles([
                new File(["duplicate"], "重复.pdf", { type: "application/pdf" }),
                new File(["new"], "新增.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        await waitFor(() => {
            expect(hook.result.current.duplicateFiles).toEqual([
                {
                    fileId: "101",
                    fileName: "重复.pdf",
                    oldFileLevelPath: "/制度库",
                    rawObj: { id: "101", file_name: "重复.pdf" },
                },
            ]);
        });
        expect(hook.result.current.uploadStep).toBe("select");
        expect(hook.result.current.uploadReviewRows).toEqual([]);
        expect(reloadFiles).toHaveBeenCalledTimes(1);
        expect(onUploaded).not.toHaveBeenCalled();
        expect(params.showToast).not.toHaveBeenCalledWith(expect.objectContaining({
            message: "上传成功",
        }));
        expect(getKnowledgeParseQueuePositionsApi).not.toHaveBeenCalled();
        expect(getSimilarCandidatesApi).not.toHaveBeenCalled();
    });

    test("uses AI folder recommendation when upload target is unselected", async () => {
        const energyFile = makeFile({ id: "201", name: "能源管理标准.pdf", parentId: "37" });
        const rootFile = makeFile({ id: "202", name: "其他资料.pdf" });
        jest.mocked(uploadFileToServerApi)
            .mockResolvedValueOnce({ file_path: "/tmp/能源管理标准.pdf" } as any)
            .mockResolvedValueOnce({ file_path: "/tmp/其他资料.pdf" } as any);
        jest.mocked(recommendUploadFoldersApi).mockImplementation(async (_spaceId, payload) => ({
            items: payload.files.map((file) => file.file_name.includes("能源")
                ? {
                    clientFileId: file.client_file_id,
                    fileName: file.file_name,
                    recommendedFolderId: "37",
                    recommendedFolderName: "能源管理",
                    recommendedFolderPath: "技术文档/能源管理",
                    reason: "命中能源",
                }
                : {
                    clientFileId: file.client_file_id,
                    fileName: file.file_name,
                    recommendedFolderId: null,
                    recommendedFolderName: "根目录",
                    recommendedFolderPath: "根目录",
                    reason: "无匹配",
                }),
        } as any));
        jest.mocked(addFilesApi)
            .mockResolvedValueOnce([energyFile] as any)
            .mockResolvedValueOnce([rootFile] as any);
        const reloadFiles = jest.fn().mockResolvedValue(undefined);
        const onUploaded = jest.fn();
        const { hook } = renderUploadDialogHook({ reloadFiles, onUploaded });

        act(() => {
            hook.result.current.handleOpenUploadDialog();
            hook.result.current.handleAddUploadFiles([
                new File(["energy"], "能源管理标准.pdf", { type: "application/pdf" }),
                new File(["other"], "其他资料.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(recommendUploadFoldersApi).toHaveBeenCalledWith("space-1", {
            files: [
                { client_file_id: expect.any(String), file_name: "能源管理标准.pdf" },
                { client_file_id: expect.any(String), file_name: "其他资料.pdf" },
            ],
        });
        expect(addFilesApi).toHaveBeenNthCalledWith(1, "space-1", {
            file_path: ["/tmp/能源管理标准.pdf"],
            parent_id: 37,
            upload_batch_key: expect.any(String),
        });
        expect(addFilesApi).toHaveBeenNthCalledWith(2, "space-1", {
            file_path: ["/tmp/其他资料.pdf"],
            parent_id: null,
            upload_batch_key: expect.any(String),
        });
        const firstBatchKey = jest.mocked(addFilesApi).mock.calls[0][1].upload_batch_key;
        const secondBatchKey = jest.mocked(addFilesApi).mock.calls[1][1].upload_batch_key;
        expect(firstBatchKey).toEqual(secondBatchKey);
        expect(firstBatchKey).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
        expect(reloadFiles).toHaveBeenCalledTimes(1);
        expect(onUploaded).toHaveBeenCalledTimes(1);
        expect(hook.result.current.uploadDialogOpen).toBe(false);
        expect(hook.result.current.uploadReviewRows).toEqual([]);
    });

    test("registers uploaded files to explicit root without AI recommendation", async () => {
        jest.mocked(addFilesApi).mockResolvedValue([makeFile()] as any);
        const { hook } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleSelectUploadFolder(null, "根目录");
            hook.result.current.handleAddUploadFiles([
                new File(["report"], "报告.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(uploadFileToServerApi).toHaveBeenCalledTimes(1);
        expect(recommendUploadFoldersApi).not.toHaveBeenCalled();
        expect(addFilesApi).toHaveBeenCalledWith("space-1", {
            file_path: ["/tmp/uploaded.pdf"],
            parent_id: null,
            upload_batch_key: expect.any(String),
        });
    });

    test("registers uploaded folder files without file category when none is selected", async () => {
        jest.mocked(addFilesApi).mockResolvedValue([makeFile()] as any);
        const { hook } = renderUploadDialogHook();
        const rootFile = new File(["report"], "报告.pdf", { type: "application/pdf" });
        Object.defineProperty(rootFile, "webkitRelativePath", { value: "研发资料/报告.pdf" });

        act(() => {
            hook.result.current.handleAddUploadFolder([rootFile]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(createFolderApi).toHaveBeenCalledWith("space-1", {
            name: "研发资料",
            parent_id: null,
        });
        expect(uploadFileToServerApi).toHaveBeenCalledWith("space-1", rootFile, "报告.pdf");
        expect(addFilesApi).toHaveBeenCalledWith("space-1", {
            file_path: ["/tmp/uploaded.pdf"],
            parent_id: 1,
            upload_batch_key: expect.any(String),
        });
    });

    test("accepts audio and video files in portal upload selections", () => {
        const { hook, params } = renderUploadDialogHook();
        const audioFile = new File(["audio"], "访谈.mp3", { type: "audio/mpeg" });
        const unsupportedFile = new File(["bin"], "安装包.exe", { type: "application/octet-stream" });

        act(() => {
            hook.result.current.handleAddUploadFiles([audioFile, unsupportedFile]);
        });

        expect(hook.result.current.uploadFiles).toHaveLength(1);
        expect(hook.result.current.uploadFiles[0].file.name).toBe("访谈.mp3");
        expect(params.showToast).toHaveBeenCalledWith(expect.objectContaining({
            message: expect.stringContaining("安装包.exe"),
        }));

        const { hook: folderHook } = renderUploadDialogHook();
        const videoFile = new File(["video"], "培训.mp4", { type: "video/mp4" });
        Object.defineProperty(videoFile, "webkitRelativePath", { value: "培训资料/培训.mp4" });

        act(() => {
            folderHook.result.current.handleAddUploadFolder([videoFile]);
        });

        expect(folderHook.result.current.uploadFiles).toHaveLength(1);
        expect(folderHook.result.current.uploadFiles[0].file.name).toBe("培训.mp4");
    });

    test("passes selected file category when registering uploaded files", async () => {
        jest.mocked(addFilesApi).mockResolvedValue([makeFile()] as any);
        const { hook } = renderUploadDialogHook();

        act(() => {
            (hook.result.current as any).handleSelectFileCategory?.("RPT");
            hook.result.current.handleAddUploadFiles([
                new File(["report"], "报告.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(addFilesApi).toHaveBeenCalledWith("space-1", {
            file_path: ["/tmp/uploaded.pdf"],
            parent_id: null,
            file_category_code: "RPT",
            file_subcategory_code: "RPT",
            upload_batch_key: expect.any(String),
        });
    });

    test("passes selected business domain and tags when registering uploaded files", async () => {
        jest.mocked(addFilesApi).mockResolvedValue([makeFile()] as any);
        const { hook } = renderUploadDialogHook();

        act(() => {
            (hook.result.current as any).handleSelectBusinessDomain?.("PP");
            (hook.result.current as any).handleToggleUploadTag?.("id:1");
            (hook.result.current as any).handleToggleUploadTag?.("name:制度");
            hook.result.current.handleAddUploadFiles([
                new File(["report"], "报告.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(addFilesApi).toHaveBeenCalledWith("space-1", {
            file_path: ["/tmp/uploaded.pdf"],
            parent_id: null,
            business_domain_code: "PP",
            manual_tag_ids: [1],
            manual_tag_names: ["制度"],
            upload_batch_key: expect.any(String),
        });
    });

    test("keeps non-duplicate review rows when user skips duplicate files", async () => {
        const duplicateFile = makeFile({
            id: "101",
            name: "重复.pdf",
            status: FileStatus.FAILED,
            oldFileLevelPath: "/制度库",
        }) as any;
        duplicateFile._raw = { id: "101", file_name: "重复.pdf" };
        const waitingFile = makeFile({
            id: "102",
            name: "新增.pdf",
            status: FileStatus.WAITING,
        });
        jest.mocked(addFilesApi).mockResolvedValue([duplicateFile, waitingFile] as any);

        const { hook } = renderUploadDialogHook();

        act(() => {
            (hook.result.current as any).handleSelectFileCategory?.("RPT");
            hook.result.current.handleAddUploadFiles([
                new File(["duplicate"], "重复.pdf", { type: "application/pdf" }),
                new File(["new"], "新增.pdf", { type: "application/pdf" }),
            ]);
        });
        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        await waitFor(() => {
            expect(hook.result.current.duplicateFiles).toHaveLength(1);
        });
        act(() => {
            hook.result.current.handleDuplicateSkip();
        });

        expect(hook.result.current.duplicateFiles).toEqual([]);
        expect(hook.result.current.uploadStep).toBe("select");
        expect(hook.result.current.uploadReviewRows).toEqual([]);
    });

    test("overwrites duplicate files then refreshes and closes the upload flow", async () => {
        const duplicateFile = makeFile({
            id: "101",
            name: "重复.pdf",
            status: FileStatus.FAILED,
            oldFileLevelPath: "/制度库",
        }) as any;
        duplicateFile._raw = { id: "101", file_name: "重复.pdf" };
        jest.mocked(addFilesApi).mockResolvedValue([duplicateFile] as any);
        jest.mocked(retryDuplicateFilesApi).mockResolvedValue(undefined as any);
        const reloadFiles = jest.fn().mockResolvedValue(undefined);

        const { hook } = renderUploadDialogHook({ reloadFiles });

        act(() => {
            hook.result.current.handleOpenUploadDialog();
            (hook.result.current as any).handleSelectFileCategory?.("RPT");
            hook.result.current.handleAddUploadFiles([
                new File(["duplicate"], "重复.pdf", { type: "application/pdf" }),
            ]);
        });
        await waitFor(() => {
            expect(hook.result.current.uploadDialogOpen).toBe(true);
        });
        await act(async () => {
            await hook.result.current.handleUploadNext();
        });
        await waitFor(() => {
            expect(hook.result.current.duplicateFiles).toHaveLength(1);
        });

        await act(async () => {
            await hook.result.current.handleDuplicateOverwrite();
        });

        expect(retryDuplicateFilesApi).toHaveBeenCalledWith("space-1", [
            { id: "101", file_name: "重复.pdf" },
        ], { file_category_code: "RPT", file_subcategory_code: "RPT" });
        expect(reloadFiles).toHaveBeenCalledTimes(1);
        expect(hook.result.current.duplicateFiles).toEqual([]);
        expect(hook.result.current.uploadDialogOpen).toBe(false);
        expect(hook.result.current.uploadReviewRows).toEqual([]);
    });

    test("preserves selected upload metadata when overwriting duplicate files", async () => {
        const duplicateFile = makeFile({
            id: "101",
            name: "重复.pdf",
            status: FileStatus.FAILED,
            oldFileLevelPath: "/制度库",
        }) as any;
        duplicateFile._raw = { id: "101", file_name: "重复.pdf" };
        jest.mocked(addFilesApi).mockResolvedValue([duplicateFile] as any);
        jest.mocked(retryDuplicateFilesApi).mockResolvedValue(undefined as any);
        const { hook } = renderUploadDialogHook();

        act(() => {
            (hook.result.current as any).handleSelectBusinessDomain?.("PP");
            (hook.result.current as any).handleToggleUploadTag?.("id:1");
            (hook.result.current as any).handleToggleUploadTag?.("name:制度");
            hook.result.current.handleAddUploadFiles([
                new File(["duplicate"], "重复.pdf", { type: "application/pdf" }),
            ]);
        });
        await act(async () => {
            await hook.result.current.handleUploadNext();
        });
        await waitFor(() => {
            expect(hook.result.current.duplicateFiles).toHaveLength(1);
        });

        await act(async () => {
            await hook.result.current.handleDuplicateOverwrite();
        });

        expect(retryDuplicateFilesApi).toHaveBeenCalledWith("space-1", [
            { id: "101", file_name: "重复.pdf" },
        ], {
            business_domain_code: "PP",
            manual_tag_ids: [1],
            manual_tag_names: ["制度"],
        });
    });

    test("loads deduplicated tag options from space tags", async () => {
        jest.mocked(getSpaceTagsApi).mockResolvedValue([
            { id: 1, name: "已有标签", business_type: "tag_library" },
            { id: 2, name: "制度", business_type: "tag_library" },
            { id: 3, name: "技术文档", business_type: "tag_library" },
        ] as any);

        const { hook } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleOpenUploadDialog();
        });

        await waitFor(() => {
            expect(getSpaceTagsApi).toHaveBeenCalledWith("space-1");
            expect(hook.result.current.uploadTagOptions).toEqual([
                { label: "已有标签", value: "name:已有标签" },
                { label: "制度", value: "name:制度" },
                { label: "技术文档", value: "name:技术文档" },
            ]);
        });
    });

    test("excludes pending review tags from upload tag options", async () => {
        jest.mocked(getSpaceTagsApi).mockResolvedValue([
            { id: 1, name: "已有标签", business_type: "tag_library" },
            { id: 2, name: "待审核标签", business_type: "tag_library", review_status: 0 },
            { id: 3, name: "制度", business_type: "tag_library", review_status: 1 },
        ] as any);

        const { hook } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleOpenUploadDialog();
        });

        await waitFor(() => {
            expect(hook.result.current.uploadTagOptions).toEqual([
                { label: "已有标签", value: "name:已有标签" },
                { label: "制度", value: "name:制度" },
            ]);
        });
    });

    test("passes tag-library upload selections as manual tag names", async () => {
        jest.mocked(getSpaceTagsApi).mockResolvedValue([
            { id: 1, name: "已有标签", business_type: "tag_library" },
        ] as any);
        jest.mocked(addFilesApi).mockResolvedValue([makeFile()] as any);
        const { hook } = renderUploadDialogHook();

        act(() => {
            hook.result.current.handleOpenUploadDialog();
        });

        await waitFor(() => {
            expect(hook.result.current.uploadTagOptions).toEqual([
                { label: "已有标签", value: "name:已有标签" },
            ]);
        });

        act(() => {
            (hook.result.current as any).handleToggleUploadTag?.("name:已有标签");
            hook.result.current.handleAddUploadFiles([
                new File(["report"], "报告.pdf", { type: "application/pdf" }),
            ]);
        });

        await act(async () => {
            await hook.result.current.handleUploadNext();
        });

        expect(addFilesApi).toHaveBeenCalledWith("space-1", {
            file_path: ["/tmp/uploaded.pdf"],
            parent_id: null,
            manual_tag_names: ["已有标签"],
            upload_batch_key: expect.any(String),
        });
    });
});
