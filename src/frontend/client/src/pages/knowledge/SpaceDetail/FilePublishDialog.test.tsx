import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { FilePublishDialog } from "./FilePublishDialog";

const mockGetTargetSpaces = jest.fn();
const mockGetLastTarget = jest.fn();
let mockCurrentUserId = "7";
const mockGetSimilarCandidates = jest.fn();
const mockSearchDocuments = jest.fn();
const mockSubmitApproval = jest.fn();
const mockShowToast = jest.fn();
const mockListKnowledgeFolders = jest.fn();
const mockGetTargetFolders = jest.fn();
const mockRefresh = jest.fn();
jest.mock("../knowledgeFileRefresh", () => ({
    dispatchKnowledgeSpaceFilesRefresh: (...args: any[]) => mockRefresh(...args),
}));

jest.mock("~/api/approval", () => ({
    getShougangFilePublishLastTargetApi: (...args: any[]) => mockGetLastTarget(...args),
    getShougangFilePublishTargetSpacesApi: (...args: any[]) => mockGetTargetSpaces(...args),
    getShougangFilePublishTargetFoldersApi: (...args: any[]) => mockGetTargetFolders(...args),
    getShougangFilePublishSimilarCandidatesApi: (...args: any[]) => mockGetSimilarCandidates(...args),
    searchShougangFilePublishDocumentsApi: (...args: any[]) => mockSearchDocuments(...args),
    submitShougangFilePublishApprovalApi: (...args: any[]) => mockSubmitApproval(...args),
}));

jest.mock("~/hooks", () => ({
    useAuthContext: () => ({ user: { id: mockCurrentUserId } }),
}));

jest.mock("~/Providers", () => ({
    useToastContext: () => ({ showToast: mockShowToast }),
}));

jest.mock("~/api/knowledge", () => ({
    listKnowledgeFolders: (...args: any[]) => mockListKnowledgeFolders(...args),
}));

jest.mock("~/components/ui", () => ({
    Button: ({ children, ...props }: any) => <button {...props}>{children}</button>,
    Dialog: ({ open, children }: any) => open ? <div>{children}</div> : null,
    DialogContent: ({ children, onPointerDownOutside: _onPointerDownOutside, ...props }: any) => (
        <div {...props}>{children}</div>
    ),
    DialogFooter: ({ children }: any) => <div>{children}</div>,
    DialogHeader: ({ children }: any) => <div>{children}</div>,
    DialogTitle: ({ children }: any) => <h2>{children}</h2>,
}));

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason?: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

const activeSpace = { id: 10, name: "团队空间", spaceLevel: "team" } as any;
const file = { id: 100, name: "制度.pdf" } as any;

describe("FilePublishDialog", () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockCurrentUserId = "7";
        mockGetLastTarget.mockResolvedValue({});
        mockGetTargetSpaces.mockResolvedValue({
            data: [
                { id: 20, name: "公共空间", space_level: "public", can_browse_files: true },
                { id: 21, name: "部门空间", space_level: "department", can_browse_files: true },
            ],
        });
        mockGetTargetFolders.mockResolvedValue({ data: [], total: 0 });
        mockListKnowledgeFolders.mockResolvedValue({ items: [], total: 0 });
        mockSearchDocuments.mockResolvedValue({ data: [] });
        mockSubmitApproval.mockResolvedValue({});
    });

    test("已发布相似文件展示提示但不能作为版本关联目标", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [{ target_document_id: 301, primary_knowledge_file_id: 110,
            title: "已发布相似文件", similarity: 0.95, can_associate: false }] });
        render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={jest.fn()} />);
        expect(await screen.findByText("目标库已有相似文档（仅供参考）")).toBeInTheDocument();
        expect(screen.getByText("已发布相似文件 · 相似度 95%")).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "推荐：已发布相似文件" })).not.toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({ target_document_id: null, target_file_id: null })));
    });

    test.each([null, 202])("独立打开弹窗恢复服务端目标和目录 %s，并提交正确位置", async (folderId) => {
        mockGetLastTarget.mockResolvedValue({ target_space_id: 21, target_folder_id: folderId, folder_path: folderId ? [201, 202] : [] });
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockGetTargetFolders.mockImplementation(async (_source, _file, _space, parent) => ({
            data: parent === null ? [{ id: 201, name: "一级目录" }, { id: 299, name: "其他目录" }] : [{ id: 202, name: "二级目录" }],
        }));
        const first = render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={jest.fn()} />);
        const label = folderId ? "选择目录二级目录" : "选择部门空间根目录";
        await waitFor(() => expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true"));
        first.unmount();
        render(<FilePublishDialog open activeSpace={activeSpace} file={{ ...file, id: 101 }} onOpenChange={jest.fn()} />);
        await waitFor(() => expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "true"));
        expect(mockGetLastTarget).toHaveBeenLastCalledWith(10, 101);
        expect(screen.getByLabelText("版本管理")).toHaveValue("");
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({
            target_space_id: "21", target_folder_id: folderId, target_document_id: null, target_file_id: null,
        })));
    });

    test.each(["space", "folder", "offline"])("上次位置 %s 失效时提示并允许手动发布", async (failure) => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        if (failure === "offline") mockGetLastTarget.mockRejectedValue(new Error("offline"));
        else mockGetLastTarget.mockResolvedValue({ target_space_id: failure === "space" ? 999 : 21, target_folder_id: 202, folder_path: [201, 202] });
        render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={jest.fn()} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        const expectedRoot = failure === "folder" ? "部门空间" : "公共空间";
        expect(screen.getByRole("button", { name: `选择${expectedRoot}根目录` })).toHaveAttribute("aria-pressed", "true");
        expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({ severity: "warning" }));
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({ target_folder_id: null })));
    });

    test.each(["file", "user", "reopen"])("%s 变化后旧恢复响应不能覆盖新选择", async (change) => {
        const oldPreference = deferred<any>();
        mockGetLastTarget.mockReturnValueOnce(oldPreference.promise).mockResolvedValue({ target_space_id: 21, target_folder_id: null });
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        const props = { activeSpace, file, onOpenChange: jest.fn() };
        const view = render(<FilePublishDialog open {...props} />);
        await waitFor(() => expect(mockGetLastTarget).toHaveBeenCalledTimes(1));
        expect(screen.getByRole("button", { name: "提交申请" })).toBeDisabled();
        if (change === "user") mockCurrentUserId = "8";
        if (change === "reopen") view.rerender(<FilePublishDialog open={false} {...props} />);
        view.rerender(<FilePublishDialog open {...props} file={change === "file" ? { ...file, id: 101 } : file} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "选择部门空间根目录" })).toHaveAttribute("aria-pressed", "true"));
        oldPreference.resolve({ target_space_id: 20, target_folder_id: 999, folder_path: [999] });
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        expect(screen.getByRole("button", { name: "选择部门空间根目录" })).toHaveAttribute("aria-pressed", "true");
        expect(mockGetTargetFolders).not.toHaveBeenCalled();
    });

    test("偏好保存失败仍提示申请已提交并关闭弹窗", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockSubmitApproval.mockResolvedValue({ decision: "pending", target_preference_saved: false });
        const close = jest.fn();
        render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={close} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(close).toHaveBeenCalledWith(false));
        expect(mockShowToast).toHaveBeenCalledWith({ message: "发布申请已提交，但上次发布路径保存失败", severity: "warning" });
    });

    test("旧提交响应不能关闭下一份文件的发布弹窗", async () => {
        const submission = deferred<any>();
        mockSubmitApproval.mockReturnValueOnce(submission.promise);
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        const close = jest.fn();
        const view = render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={close} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledTimes(1));
        view.rerender(<FilePublishDialog open activeSpace={activeSpace} file={{ ...file, id: 101 }} onOpenChange={close} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        submission.resolve({ decision: "pending" });
        await waitFor(() => expect(mockRefresh).toHaveBeenCalledWith(10));
        expect(close).not.toHaveBeenCalled();
        expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled();
    });

    test("切换文件后旧版本搜索结果不能进入新发布申请", async () => {
        const oldSearch = deferred<any>();
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockSearchDocuments.mockReturnValueOnce(oldSearch.promise).mockResolvedValue({ data: [], has_more: false });
        const view = render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={jest.fn()} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.change(screen.getByPlaceholderText("搜索目标空间文档..."), { target: { value: "旧搜索" } });
        await waitFor(() => expect(mockSearchDocuments).toHaveBeenCalledWith(100, "20", "旧搜索", 0));
        view.rerender(<FilePublishDialog open activeSpace={activeSpace} file={{ ...file, id: 101 }} onOpenChange={jest.fn()} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        oldSearch.resolve({ data: [{ target_file_id: 999, title: "旧文件搜索结果" }], has_more: false });
        fireEvent.change(screen.getByPlaceholderText("搜索目标空间文档..."), { target: { value: "新搜索" } });
        await waitFor(() => expect(mockSearchDocuments).toHaveBeenCalledWith(101, "20", "新搜索", 0));
        expect(screen.queryByText("旧文件搜索结果")).not.toBeInTheDocument();
        expect(screen.getByLabelText("版本管理")).toHaveValue("");
    });

    test.each(["pending", "executed"])("发布返回 %s 后通知源和目标知识库刷新", async (decision) => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockSubmitApproval.mockResolvedValue({ decision });
        render(<FilePublishDialog open activeSpace={activeSpace} file={file} onOpenChange={jest.fn()} />);
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockRefresh).toHaveBeenCalledWith(10));
        expect(mockRefresh).toHaveBeenCalledWith("20");
    });

    test("推荐文件返回前展示加载态", async () => {
        const similar = deferred<{ data: any[] }>();
        mockGetSimilarCandidates.mockReturnValue(similar.promise);

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(mockGetTargetSpaces).toHaveBeenCalledWith(10, 100));
        await waitFor(() => expect(mockGetSimilarCandidates).toHaveBeenCalledWith(100, "20"));

        expect(screen.getByText("申请理由")).toBeInTheDocument();
        expect(screen.queryByText("申请意见")).not.toBeInTheDocument();
        expect(screen.getByRole("option", { name: "推荐加载中..." })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "提交申请" })).toBeDisabled();

        similar.resolve({ data: [] });
        await waitFor(() => {
            expect(screen.queryByRole("option", { name: "推荐加载中..." })).not.toBeInTheDocument();
        });
    });

    test("目标库有可关联相似文件时默认选中推荐文档", async () => {
        mockGetSimilarCandidates.mockResolvedValue({
            data: [
                { target_document_id: 301, title: "已发布相似文件", similarity: 0.99, can_associate: false },
                { target_document_id: 302, title: "推荐制度", similarity: 0.91 },
                { target_document_id: 303, title: "次优推荐", similarity: 0.8 },
            ],
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await screen.findByRole("option", { name: "推荐：推荐制度" });
        await waitFor(() => expect(screen.getByLabelText("版本管理")).toBeEnabled());
        expect(screen.getByText("已发布相似文件 · 相似度 99%")).toBeInTheDocument();
        expect(screen.queryByRole("option", { name: "推荐：已发布相似文件" })).not.toBeInTheDocument();
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:302");
        expect(screen.getByText("已选择：推荐制度")).toBeInTheDocument();

        fireEvent.change(screen.getByLabelText("版本管理"), { target: { value: "" } });
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({
            target_document_id: null,
            target_file_id: null,
        })));
    });

    test("默认推荐会随提交带上，换目标库后改选新库推荐", async () => {
        mockGetSimilarCandidates
            .mockResolvedValueOnce({ data: [{ target_document_id: 301, title: "旧空间推荐" }] })
            .mockResolvedValueOnce({ data: [{ target_document_id: 401, title: "新空间推荐" }] });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:301"));
        fireEvent.click(screen.getByRole("button", { name: "选择部门空间根目录" }));
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("");
        await waitFor(() => expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:401"));
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({
            target_space_id: "21",
            target_document_id: 401,
            target_file_id: null,
        })));
    });

    test("同一目标库内切换目录保留已默认的推荐文档", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [{ target_document_id: 301, title: "推荐制度" }] });
        mockGetTargetFolders.mockResolvedValue({ data: [{ id: 301, name: "制度目录" }] });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:301"));
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "展开公共空间目录" }));
        fireEvent.click(await screen.findByRole("button", { name: "选择目录制度目录" }));
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:301");
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));
        await waitFor(() => expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({
            target_space_id: "20",
            target_folder_id: 301,
            target_document_id: 301,
        })));
    });

    test("推荐返回前选择搜索结果后不被推荐覆盖", async () => {
        const similar = deferred<{ data: any[] }>();
        mockGetSimilarCandidates.mockReturnValue(similar.promise);
        mockSearchDocuments.mockResolvedValue({
            data: [{ target_file_id: 300, title: "手动关联.pdf" }],
            has_more: false,
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(mockGetSimilarCandidates).toHaveBeenCalledWith(100, "20"));
        fireEvent.change(screen.getByPlaceholderText("搜索目标空间文档..."), { target: { value: "手动" } });
        fireEvent.click(await screen.findByRole("button", { name: "手动关联.pdf" }));
        similar.resolve({ data: [{ target_document_id: 301, title: "推荐制度" }] });
        await waitFor(() => expect(screen.queryByRole("option", { name: "推荐加载中..." })).not.toBeInTheDocument());
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("file:300");
        expect(screen.getByText("已选择：手动关联.pdf")).toBeInTheDocument();
    });

    test("切换目标空间时立即清空旧推荐和已选版本", async () => {
        const secondSimilar = deferred<{ data: any[] }>();
        mockGetSimilarCandidates
            .mockResolvedValueOnce({
                data: [{ target_document_id: 301, title: "旧空间文件" }],
            })
            .mockReturnValueOnce(secondSimilar.promise);

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await screen.findByRole("option", { name: "推荐：旧空间文件" });
        fireEvent.click(screen.getByRole("button", { name: "选择部门空间根目录" }));

        expect(screen.queryByRole("option", { name: "推荐：旧空间文件" })).not.toBeInTheDocument();
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("");

        secondSimilar.resolve({ data: [] });
        await waitFor(() => {
            expect(screen.queryByRole("option", { name: "推荐加载中..." })).not.toBeInTheDocument();
        });
    });

    test("版本管理关闭时禁用版本关联选择", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [{ target_document_id: 301, title: "推荐文件" }] });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled={false}
            />,
        );

        await screen.findByRole("option", { name: "不关联新版本" });

        expect(screen.getByLabelText("版本管理")).toBeDisabled();
        expect(screen.queryByRole("option", { name: "推荐：推荐文件" })).not.toBeInTheDocument();
    });

    test("关键字防抖搜索并在内嵌结果中选择 target_file_id", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        const search = deferred<{ data: any[]; has_more: boolean }>();
        mockSearchDocuments.mockReturnValue(search.promise);

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(mockGetSimilarCandidates).toHaveBeenCalledWith(100, "20"));
        fireEvent.change(screen.getByPlaceholderText("搜索目标空间文档..."), { target: { value: "桃" } });
        await waitFor(() => {
            expect(mockSearchDocuments).toHaveBeenCalledWith(100, "20", "桃", 0);
        });

        search.resolve({
            data: [{ target_file_id: 300, title: "桃新品种经济效益分析.pdf", doc_code: "SGGF-STD-PP-20260500000004" }],
            has_more: false,
        });

        const result = await screen.findByRole("button", { name: "桃新品种经济效益分析.pdf" });
        expect(screen.getByText("SGGF-STD-PP-20260500000004")).toBeInTheDocument();
        fireEvent.click(result);
        expect(screen.getByText("已选择：桃新品种经济效益分析.pdf")).toBeInTheDocument();
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));

        await waitFor(() => {
            expect(mockSubmitApproval).toHaveBeenCalledWith({
                source_space_id: 10,
                source_file_id: 100,
                target_space_id: "20",
                target_folder_id: null,
                target_document_id: null,
                target_file_id: 300,
                reason: undefined,
            });
        });
    });

    test("按类型展示目标空间目录树并提交所选目录", async () => {
        mockGetTargetSpaces.mockResolvedValue({
            data: [
                { id: 20, name: "公共空间", space_level: "public", can_browse_files: true },
                { id: 30, name: "团队空间", space_level: "team", can_browse_files: true },
            ],
        });
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockGetTargetFolders.mockResolvedValueOnce({
            data: [{ id: 301, name: "制度目录", level: 1 }],
            total: 1,
        });

        render(
            <FilePublishDialog
                open
                activeSpace={{ id: 10, name: "个人空间", spaceLevel: "personal" } as any}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await screen.findByText("公共知识库");
        expect(screen.getByText("团队/科室知识库")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "选择公共空间根目录" })).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "展开团队空间目录" }));
        await waitFor(() => {
            expect(mockGetTargetFolders).toHaveBeenCalledWith(10, 100, 30, null);
        });
        expect(mockListKnowledgeFolders).not.toHaveBeenCalled();
        fireEvent.click(await screen.findByRole("button", { name: "选择目录制度目录" }));
        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));

        await waitFor(() => {
            expect(mockSubmitApproval).toHaveBeenCalledWith(expect.objectContaining({
                source_space_id: 10,
                source_file_id: 100,
                target_space_id: "30",
                target_folder_id: 301,
            }));
        });
    });

    test("按名称搜索候选知识库并在隐藏当前选择时清理关联状态", async () => {
        mockGetTargetSpaces.mockResolvedValue({
            data: [
                { id: 20, name: "Public Library", space_level: "public", can_browse_files: true },
                { id: 21, name: "Department Library", space_level: "department", can_browse_files: true },
            ],
        });
        mockGetSimilarCandidates.mockResolvedValue({
            data: [{ target_document_id: 301, title: "已选版本" }],
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await screen.findByRole("button", { name: "选择Public Library根目录" });
        fireEvent.change(await screen.findByLabelText("版本管理"), {
            target: { value: "document:301" },
        });
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("document:301");

        const targetSearch = screen.getByPlaceholderText("搜索候选知识库");
        fireEvent.change(targetSearch, { target: { value: "  DEPARTMENT  " } });

        await waitFor(() => {
            expect(screen.queryByRole("button", { name: "选择Public Library根目录" })).not.toBeInTheDocument();
        });
        expect(screen.getByRole("button", { name: "选择Department Library根目录" })).toBeInTheDocument();
        expect((screen.getByLabelText("版本管理") as HTMLSelectElement).value).toBe("");
        expect(screen.getByRole("button", { name: "提交申请" })).toBeDisabled();

        fireEvent.change(targetSearch, { target: { value: "" } });
        expect(await screen.findByRole("button", { name: "选择Public Library根目录" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "选择Department Library根目录" })).toBeInTheDocument();
    });

    test("知识空间节点不使用文件夹图标", async () => {
        mockGetTargetSpaces.mockResolvedValue({
            data: [{ id: 20, name: "公共空间", space_level: "public", can_browse_files: true }],
        });
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        mockGetTargetFolders.mockResolvedValueOnce({
            data: [{ id: 301, name: "制度目录", level: 1 }],
            total: 1,
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        const rootButton = await screen.findByRole("button", { name: "选择公共空间根目录" });
        expect(rootButton.querySelector(".lucide-folder, .lucide-folder-open")).toBeNull();

        fireEvent.click(screen.getByRole("button", { name: "展开公共空间目录" }));
        const folderButton = await screen.findByRole("button", { name: "选择目录制度目录" });
        expect(folderButton.querySelector(".lucide-folder, .lucide-folder-open")).not.toBeNull();
    });

    test("后端返回无目标查看权限候选时前端不展示且不查询目标内容", async () => {
        mockGetTargetSpaces.mockResolvedValue({
            data: [{
                id: 20,
                name: "部门空间",
                space_level: "department",
                can_browse_files: false,
            }],
        });
        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(mockGetTargetSpaces).toHaveBeenCalledWith(10, 100));
        expect(screen.queryByRole("button", { name: "选择部门空间根目录" })).not.toBeInTheDocument();
        expect(await screen.findByText("暂无可发布目标")).toBeInTheDocument();
        expect(screen.queryByText("无目标库读取权限，仅可选择发布目录")).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "提交申请" })).toBeDisabled();
        expect(screen.getByLabelText("版本管理")).toBeDisabled();
        expect(screen.getByPlaceholderText("搜索目标空间文档...")).toBeDisabled();
        expect(mockGetSimilarCandidates).not.toHaveBeenCalled();
        expect(mockSearchDocuments).not.toHaveBeenCalled();
        expect(mockGetTargetFolders).not.toHaveBeenCalled();
    });

    test("发布弹窗限制在视口内并让内容区滚动", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={jest.fn()}
                versionManagementEnabled
            />,
        );

        const dialogContent = await screen.findByTestId("file-publish-dialog");
        expect(dialogContent).toHaveClass("!flex", "max-h-[calc(100dvh-48px)]", "overflow-hidden");
        expect(screen.getByTestId("file-publish-dialog-body")).toHaveClass("min-h-0", "overflow-y-auto");
    });

    test("审批配置异常时不关闭弹窗且不提示成功", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        const onOpenChange = jest.fn();
        mockSubmitApproval.mockResolvedValue({
            decision: "exception",
            exception_type: "route_missing",
            instance_id: 135,
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={onOpenChange}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));

        await waitFor(() => {
            expect(mockShowToast).toHaveBeenCalledWith({
                message: "审批配置未匹配，请联系管理员处理后重试",
                severity: "error",
            });
        });
        expect(mockShowToast).not.toHaveBeenCalledWith({
            message: "已提交发布申请",
            severity: "success",
        });
        expect(onOpenChange).not.toHaveBeenCalledWith(false);
        expect(mockRefresh).not.toHaveBeenCalled();
    });

    test("目标知识库存在相同内容时展示后端提示且不关闭弹窗", async () => {
        mockGetSimilarCandidates.mockResolvedValue({ data: [] });
        const onOpenChange = jest.fn();
        mockSubmitApproval.mockRejectedValue({
            response: {
                status: 409,
                data: { detail: "目标知识库已存在相同内容的文件，不能重复发布" },
            },
        });

        render(
            <FilePublishDialog
                open
                activeSpace={activeSpace}
                file={file}
                onOpenChange={onOpenChange}
                versionManagementEnabled
            />,
        );

        await waitFor(() => expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled());
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));

        await waitFor(() => {
            expect(mockShowToast).toHaveBeenCalledWith({
                message: "目标知识库已存在相同内容的文件，不能重复发布",
                severity: "error",
            });
        });
        expect(onOpenChange).not.toHaveBeenCalledWith(false);
        expect(mockRefresh).not.toHaveBeenCalled();
    });
});
