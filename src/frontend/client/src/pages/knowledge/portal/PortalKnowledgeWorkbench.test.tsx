import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "fs";
import path from "path";
import { RecoilRoot } from "recoil";
import { NotificationSeverity } from "~/common";
import PortalKnowledgeWorkbench from "./PortalKnowledgeWorkbench";
import {
    getShougangFilePublishSimilarCandidatesApi,
    getShougangFilePublishLastTargetApi,
    getShougangFilePublishTargetFoldersApi,
    getShougangFilePublishTargetSpacesApi,
    applyDepartmentFileViewApi,
    getDepartmentFileViewStatusApi,
    searchShougangFilePublishDocumentsApi,
    submitShougangFilePublishApprovalApi,
    submitShougangKnowledgeSpaceCreateApprovalApi,
} from "~/api/approval";
import {
    FileStatus,
    FileType,
    SpaceLevel,
    SpaceRole,
    SpaceSortType,
    VisibilityType,
    addFilesApi,
    batchDeleteApi,
    batchDownloadApi,
    batchRetryApi,
    checkSensitiveWordsApi,
    createFolderApi,
    createSpaceApi,
    deleteSpaceApi,
    downloadWatermarkedKnowledgeFileApi,
    getCreateSpaceOptionsApi,
    getDepartmentSpacesApi,
    getFilePreviewApi,
    getFolderParentPathApi,
    getPortalDiscoverableSpacesApi,
    getPortalFilePreviewApi,
    getPortalSpaceFolderStatsApi,
    getPortalSpaceChildrenApi,
    getFileStatsApi,
    getGroupedSpacesApi,
    getKnowledgeParseQueuePositionsApi,
    getJoinedSpacesApi,
    getSimilarCandidatesApi,
    getMineSpacesApi,
    getSpacesByLevelApi,
    getSpaceChildrenApi,
    getSpaceFileCountApi,
    getSpaceFolderStatsApi,
    getSpaceInfoApi,
    getSpaceTagsApi,
    importWebLinkApi,
    linkAsNewVersionApi,
    listMyUploadedFilesApi,
    listKnowledgeFolders,
    listPortalFavoritesApi,
    moveUploadedFileFolderApi,
    pinSpaceApi,
    recommendUploadFoldersApi,
    removePortalFavoriteApi,
    searchSpaceChildrenApi,
    unsubscribeSpaceApi,
    updateFileEncoding,
    updateSpaceApi,
    uploadFileToServerApi,
} from "~/api/knowledge";
import store from "~/store";

function stripComments(source: string): string {
    return source
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/^\s*\/\/.*$/gm, "");
}

const mockShowToast = jest.fn();
const mockConfirm = jest.fn();
const mockUseKnowledgeSpaceActionPermissions = jest.fn();
const mockCheckPermission = jest.fn();
const mockGetPublicSpaceFilePermissionsApi = jest.fn();
const mockClipboardWriteText = jest.fn();
const mockHandleUploadFile = jest.fn();
const mockHandleDirectDuplicateSkip = jest.fn();
const mockHandleDirectDuplicateOverwrite = jest.fn();
const mockUseFileUpload = jest.fn();
const mockUpdateFileTagsApi = jest.fn();
let mockSearchParams = "";
const mockSearchParamsListeners = new Set<() => void>();
const mockSetSearchParams = jest.fn((nextInit: unknown) => {
    const prev = new URLSearchParams(mockSearchParams);
    const next = typeof nextInit === "function"
        ? (nextInit as (prev: URLSearchParams) => URLSearchParams | Record<string, string> | string)(prev)
        : nextInit;
    mockSearchParams = (
        next instanceof URLSearchParams
            ? next
            : new URLSearchParams(next as string | Record<string, string>)
    ).toString();
    mockSearchParamsListeners.forEach((listener) => listener());
});
let mockCreateSpaceConfirmResult: any;

function createMockFileUpload(overrides: Record<string, any> = {}) {
    return {
        creatingFolder: null,
        uploadingFiles: [],
        duplicateFiles: [],
        handleCreateFolder: jest.fn(),
        handleUploadFile: mockHandleUploadFile,
        handleUploadFolder: jest.fn(),
        handleCancelCreateFolder: jest.fn(),
        handleRenameFile: jest.fn(),
        handleDeleteFile: jest.fn(),
        handleMoveFile: jest.fn(),
        handleEditTags: jest.fn(),
        handleDuplicateSkip: mockHandleDirectDuplicateSkip,
        handleDuplicateOverwrite: mockHandleDirectDuplicateOverwrite,
        ...overrides,
    };
}

jest.mock("react-router-dom", () => {
    const React = jest.requireActual("react") as typeof import("react");
    return {
        ...jest.requireActual("react-router-dom"),
        useSearchParams: () => {
            const [, bump] = React.useReducer((value: number) => value + 1, 0);
            React.useEffect(() => {
                mockSearchParamsListeners.add(bump);
                return () => {
                    mockSearchParamsListeners.delete(bump);
                };
            }, []);
            return [new URLSearchParams(mockSearchParams), mockSetSearchParams];
        },
    };
});

jest.mock("~/Providers", () => ({
    useToastContext: () => ({
        showToast: mockShowToast,
    }),
    useConfirm: () => mockConfirm,
}));

jest.mock("~/hooks", () => ({
    useAuthContext: () => ({ user: { role: "user" } }),
    useLocalize: () => (key: string) => key,
    useMediaQuery: () => false,
    usePrefersMobileLayout: () => false,
    useScrollRevealRef: () => jest.fn(),
    useVersionManagementEnabled: () => false,
}));

jest.mock("~/hooks/queries/endpoints/queries", () => ({
    useGetBsConfig: () => ({
        data: {
            shougang: {
                enabled: true,
                file_encoding: {
                    document_types: [
                        { code: "RPT", label: "报告" },
                        { code: "STD", label: "标准规范" },
                    ],
                },
            },
        },
    }),
    useGetPortalMetadataConfig: () => ({
        data: {
            document_types: [],
            business_domain_options: [],
        },
    }),
}));

jest.mock("~/components/ui", () => ({
    Button: ({ children, ...props }: any) => <button {...props}>{children}</button>,
    Checkbox: ({ checked, onCheckedChange, ...props }: any) => (
        <input
            type="checkbox"
            checked={checked === true}
            aria-checked={checked === "indeterminate" ? "mixed" : Boolean(checked)}
            onChange={() => onCheckedChange?.(!(checked === true))}
            {...props}
        />
    ),
    Dialog: ({ open, children }: any) => (open ? <div>{children}</div> : null),
    DialogContent: ({ children }: any) => <div>{children}</div>,
    DialogFooter: ({ children }: any) => <div>{children}</div>,
    DialogHeader: ({ children }: any) => <div>{children}</div>,
    DialogTitle: ({ children }: any) => <div>{children}</div>,
    DropdownMenu: ({ children }: any) => <div>{children}</div>,
    DropdownMenuTrigger: ({ children }: any) => <div>{children}</div>,
    DropdownMenuContent: ({ children }: any) => <div>{children}</div>,
    DropdownMenuItem: ({ children, disabled, onClick }: any) => (
        <button type="button" disabled={disabled} onClick={onClick}>
            {children}
        </button>
    ),
    DropdownMenuSeparator: () => <hr />,
    Input: (props: any) => <input {...props} />,
}));

jest.mock("~/components/ui/DropdownMenu", () => ({
    DropdownMenu: ({ children }: any) => <div>{children}</div>,
    DropdownMenuTrigger: ({ children }: any) => <div>{children}</div>,
    DropdownMenuContent: ({ children }: any) => <div>{children}</div>,
    DropdownMenuItem: ({ children, disabled, onClick }: any) => (
        <button type="button" disabled={disabled} onClick={onClick}>
            {children}
        </button>
    ),
    DropdownMenuCheckboxItem: ({ children, checked, onCheckedChange, onSelect }: any) => (
        <button
            type="button"
            aria-pressed={Boolean(checked)}
            onClick={(event) => {
                onSelect?.(event);
                onCheckedChange?.(!checked);
            }}
        >
            {children}
        </button>
    ),
}));

jest.mock("../FilePreview", () => ({
    __esModule: true,
    default: () => <div data-testid="file-preview" />,
}));

jest.mock("../SpaceDetail/EditTagsModal", () => ({
    EditTagsModal: ({ isOpen, spaceId, fileId, fileIds, initialTagIds, onSaved }: any) => (
        isOpen ? (
            <div data-testid="edit-tags-modal">
                编辑标签弹窗
                <span data-testid="edit-tags-space-id">{spaceId}</span>
                <span data-testid="edit-tags-file-id">{fileId}</span>
                <span data-testid="edit-tags-initial-ids">{(initialTagIds || []).join(",")}</span>
                <button
                    type="button"
                    onClick={async () => {
                        await mockUpdateFileTagsApi(spaceId, fileId, [3]);
                        await onSaved?.([{ id: 3, name: "新标签" }]);
                    }}
                >
                    保存标签
                </button>
                {fileIds && <button onClick={() => onSaved([{ id: 3, name: "新标签" }], { fileIds, mode: "overwrite" })}>覆盖标签</button>}
            </div>
        ) : null
    ),
}));

jest.mock("../SpaceDetail/AiChat/KnowledgeAiPanel", () => ({
    KnowledgeAiPanel: ({ spaceId, folderId, contextLabel, onClose }: any) => (
        <div data-testid="knowledge-ai-panel">
            <span>space:{spaceId}</span>
            <span>folder:{folderId || ""}</span>
            <span>context:{contextLabel}</span>
            <button type="button" onClick={onClose}>关闭知识AI</button>
        </div>
    ),
}));

jest.mock("~/pages/Subscription/AiChat/AiAssistantPanel", () => ({
    AiAssistantPanel: ({ fileChat, onClose, portalDrawer }: any) => (
        <div data-testid="ai-assistant-panel">
            文件AI:{fileChat?.spaceId}:{fileChat?.fileId}
            门户抽屉模式:{String(Boolean(portalDrawer))}
            <button type="button" onClick={onClose}>关闭AI组件</button>
        </div>
    ),
}));

jest.mock("../SpaceDetail/KnowledgeSpaceShareDialog", () => ({
    KnowledgeSpaceShareDialog: ({ open, resourceName, resourceType }: any) => (
        open ? <div data-testid="space-share-dialog">成员管理:{resourceType}:{resourceName}</div> : null
    ),
}));

jest.mock("~/components/approval/ApprovalCenterDialog", () => ({
    ApprovalCenterDialog: ({ open, target }: any) => (
        open ? <div data-testid="approval-center-dialog">审批中心:{target?.tab}</div> : null
    ),
}));

jest.mock("~/components/NotificationsDialog", () => ({
    NotificationsDialog: ({ open }: any) => (
        open ? <div data-testid="notifications-dialog">消息</div> : null
    ),
}));

jest.mock("~/components/ui/icon/File", () => ({
    __esModule: true,
    default: ({ type, className }: any) => (
        <span data-testid={`legacy-file-icon-${type}`} className={className} />
    ),
}));

jest.mock("../CreateKnowledgeSpaceDrawer", () => ({
    CreateKnowledgeSpaceDrawer: ({ open, initialSpaceLevel, mode = "create", editingSpace, showApprovalReason, showSuccessManageMembers, canEditDepartmentBinding, isSystemAdmin, onConfirm }: any) => {
        if (!open) return null;
        const successManageMembersVisible = typeof showSuccessManageMembers === "function"
            ? showSuccessManageMembers(initialSpaceLevel)
            : showSuccessManageMembers !== false;
        return (
            <div data-testid="create-space-drawer">
                mode:{mode}
                initial:{initialSpaceLevel}
                editing:{editingSpace?.name || ""}
                editingDepartment:{editingSpace?.departmentId || ""}
                approvalReason:{String(Boolean(showApprovalReason))}
                successManageMembers:{String(successManageMembersVisible)}
                canEditDepartmentBinding:{String(Boolean(canEditDepartmentBinding))}
                isSystemAdmin:{String(Boolean(isSystemAdmin))}
                <button
                    type="button"
                    onClick={async () => {
                        mockCreateSpaceConfirmResult = await onConfirm?.({
                            name: "新空间",
                            description: "说明",
                            reason: "申请创建团队知识库",
                            joinPolicy: "review",
                            publishToSquare: "no",
                            spaceLevel: initialSpaceLevel,
                            departmentId: canEditDepartmentBinding && (editingSpace?.isClinic || editingSpace?.spaceLevel === "department") ? 12 : undefined,
                            autoTagEnabled: false,
                            autoTagLibraryIds: [],
                        });
                    }}
                >
                    提交创建
                </button>
            </div>
        );
    },
}));

jest.mock("../hooks/useKnowledgeSpacePermissions", () => ({
    useKnowledgeSpaceActionPermissions: (...args: any[]) => mockUseKnowledgeSpaceActionPermissions(...args),
    isSystemAdmin: (role?: string) => role === "admin",
    hasRoleBasedSpaceActionBypass: (space: { role?: string; spaceLevel?: string }) => (
        space.role === "creator"
        || (space.role === "admin" && space.spaceLevel !== "department")
    ),
    hasKnowledgeSpacePermission: (
        permissions: Record<string, string[]>,
        spaceId: string | number,
        permissionId: string,
    ) => permissions[String(spaceId)]?.includes(permissionId) ?? false,
}));

jest.mock("../hooks/useFileManager", () => ({
    applyKnowledgeFileAliasDecision: jest.requireActual("../hooks/useFileManager").applyKnowledgeFileAliasDecision,
    useFileManager: () => ({
        files: [],
        setFiles: jest.fn(),
        total: 0,
        setTotal: jest.fn(),
        pageSize: 20,
        currentPage: 1,
        currentFolderId: undefined,
        currentPath: [],
        loading: false,
        loadFiles: jest.fn(),
        handleSearch: jest.fn(),
        handleNavigateFolder: jest.fn(),
        handlePageChange: jest.fn(),
    }),
}));

jest.mock("../hooks/useFileUpload", () => ({
    useFileUpload: (...args: any[]) => mockUseFileUpload(...args),
}));

jest.mock("~/api/permission", () => ({
    checkPermission: (...args: any[]) => mockCheckPermission(...args),
    canOpenPermissionDialog: jest.fn(),
}));

jest.mock("~/api/approval", () => ({
    applyDepartmentFileViewApi: jest.fn(),
    getDepartmentFileViewStatusApi: jest.fn(),
    submitShougangKnowledgeSpaceCreateApprovalApi: jest.fn(),
    getShougangFilePublishTargetFoldersApi: jest.fn(),
    getShougangFilePublishTargetSpacesApi: jest.fn(),
    getShougangFilePublishLastTargetApi: jest.fn(),
    getShougangFilePublishSimilarCandidatesApi: jest.fn(),
    searchShougangFilePublishDocumentsApi: jest.fn(),
    submitShougangFilePublishApprovalApi: jest.fn(),
}));

jest.mock("~/api/knowledge", () => ({
    FileStatus: {
        SUCCESS: "success",
        VIOLATION: "violation",
        UPLOADING: "uploading",
        PROCESSING: "processing",
        WAITING: "waiting",
        REBUILDING: "rebuilding",
        FAILED: "failed",
        TIMEOUT: "timeout",
    },
    FileType: {
        FOLDER: "folder",
        FILE: "file",
        MD: "md",
        PDF: "pdf",
        DOC: "doc",
    },
    SpaceRole: {
        CREATOR: "creator",
        ADMIN: "admin",
        MEMBER: "member",
    },
    SpaceSortType: {
        UPDATE_TIME: "update_time",
        SORT_WEIGHT: "sort_weight",
    },
    SortType: {
        NAME: "file_name",
        TYPE: "file_type",
        SIZE: "file_size",
        UPDATE_TIME: "update_time",
    },
    SortDirection: {
        ASC: "asc",
        DESC: "desc",
    },
    SpaceLevel: {
        PUBLIC: "public",
        DEPARTMENT: "department",
        TEAM: "team",
        PERSONAL: "personal",
    },
    VisibilityType: {
        PUBLIC: "public",
        PRIVATE: "private",
        APPROVAL: "approval",
    },
    isPendingReviewTagStatus: (reviewStatus?: number | null) => reviewStatus === 0,
    isWebLinkKnowledgeFile: jest.requireActual("~/api/knowledge").isWebLinkKnowledgeFile,
    getGroupedSpacesApi: jest.fn(),
    getKnowledgeParseQueuePositionsApi: jest.fn(),
    getCreateSpaceOptionsApi: jest.fn(),
    createSpaceApi: jest.fn(),
    createFolderApi: jest.fn(),
    listKnowledgeFolders: jest.fn(),
    getMineSpacesApi: jest.fn(),
    getSpacesByLevelApi: jest.fn(),
    getJoinedSpacesApi: jest.fn(),
    getDepartmentSpacesApi: jest.fn(),
    getSpaceInfoApi: jest.fn(),
    updateSpaceApi: jest.fn(),
    deleteSpaceApi: jest.fn(),
    unsubscribeSpaceApi: jest.fn(),
    pinSpaceApi: jest.fn(),
    getSpaceChildrenApi: jest.fn(),
    getFolderParentPathApi: jest.fn(),
    getPublicSpaceFilePermissionsApi: (...args: any[]) => mockGetPublicSpaceFilePermissionsApi(...args),
    getSpaceFileCountApi: jest.fn(),
    getSpaceFolderStatsApi: jest.fn(),
    getSpaceTagsApi: jest.fn(),
    searchSpaceChildrenApi: jest.fn(),
    importWebLinkApi: jest.fn(),
    uploadFileToServerApi: jest.fn(),
    addFilesApi: jest.fn(),
    recommendUploadFoldersApi: jest.fn(),
    listMyUploadedFilesApi: jest.fn(),
    listPortalFavoritesApi: jest.fn(),
    moveUploadedFileFolderApi: jest.fn(),
    removePortalFavoriteApi: jest.fn(),
    getSimilarCandidatesApi: jest.fn(),
    linkAsNewVersionApi: jest.fn(),
    batchDownloadApi: jest.fn(),
    batchDeleteApi: jest.fn(),
    batchRetryApi: jest.fn(),
    checkSensitiveWordsApi: jest.fn(),
    downloadWatermarkedKnowledgeFileApi: jest.fn(),
    getFilePreviewApi: jest.fn(),
    getPortalDiscoverableSpacesApi: jest.fn(),
    getPortalFilePreviewApi: jest.fn(),
    getPortalSpaceFolderStatsApi: jest.fn(),
    getPortalSpaceChildrenApi: jest.fn(),
    getFileStatsApi: jest.fn(),
    groupSpaceTagsByLibrary: jest.fn(() => []),
    updateFileEncoding: jest.fn(),
    updateFileTagsApi: (...args: any[]) => mockUpdateFileTagsApi(...args),
    fileStatusToNumber: jest.fn((status) => {
        const map: Record<string, number> = {
            processing: 1,
            success: 2,
            failed: 3,
            rebuilding: 4,
            waiting: 5,
            timeout: 6,
            violation: 7,
            uploading: 0,
        };
        return map[String(status)] ?? 0;
    }),
}));

const makeSpace = (id: string, name: string, overrides: Record<string, any> = {}) => ({
    id,
    name,
    description: "",
    icon: "",
    visibility: "public",
    creator: "tester",
    creatorId: "1",
    memberCount: 1,
    fileCount: 0,
    totalFileCount: 0,
    role: SpaceRole.MEMBER,
    isPinned: false,
    createdAt: "",
    updatedAt: "",
    tags: [],
    spaceLevel: SpaceLevel.PERSONAL,
    ...overrides,
});

const makeDefaultFavoriteSpace = () => makeSpace("favorite-space", "我的收藏", {
    role: SpaceRole.CREATOR,
    spaceLevel: SpaceLevel.PERSONAL,
    isFavorite: true,
});

const makeGroupedSpaces = (overrides: Record<string, any> = {}) => ({
    publicSpaces: [],
    departmentSpaces: [],
    teamSpaces: [],
    personalSpaces: [],
    ...overrides,
});

async function resolveMockSpacesByLevel(spaceLevel: SpaceLevel, params?: { order_by?: string }) {
    const groupedSpaces = await jest.mocked(getGroupedSpacesApi)(params);
    if (spaceLevel === SpaceLevel.PUBLIC) return groupedSpaces.publicSpaces;
    if (spaceLevel === SpaceLevel.DEPARTMENT) return groupedSpaces.departmentSpaces;
    if (spaceLevel === SpaceLevel.TEAM) return groupedSpaces.teamSpaces;
    return groupedSpaces.personalSpaces;
}

const makeFile = (id: string, name: string, overrides: Record<string, any> = {}) => ({
    id,
    name,
    type: FileType.MD,
    size: 1024,
    status: FileStatus.SUCCESS,
    tags: [],
    path: name,
    parentId: undefined,
    spaceId: "personal-1",
    createdAt: "",
    updatedAt: "",
    ...overrides,
});

function formatLocalDateTime(date: Date) {
    const yyyy = date.getFullYear();
    const mm = String(date.getMonth() + 1).padStart(2, "0");
    const dd = String(date.getDate()).padStart(2, "0");
    const HH = String(date.getHours()).padStart(2, "0");
    const min = String(date.getMinutes()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd} ${HH}:${min}`;
}

function toLocalDateTimeInput(date: Date) {
    return `${formatLocalDateTime(date).replace(" ", "T")}:00`;
}

function renderWorkbench(initialEntry = "/knowledge-portal", currentUser?: Record<string, any>) {
    mockSearchParams = new URL(initialEntry, "http://localhost").search.slice(1);
    const queryClient = new QueryClient({
        defaultOptions: {
            queries: {
                retry: false,
            },
        },
    });

    const view = render(
        <QueryClientProvider client={queryClient}>
            <RecoilRoot initializeState={({ set }) => {
                if (currentUser) set(store.user, currentUser as any);
            }}>
                <PortalKnowledgeWorkbench />
            </RecoilRoot>
        </QueryClientProvider>,
    );
    return { ...view, queryClient };
}

function openMyUploadsFromPortalShell() {
    act(() => {
        window.dispatchEvent(new MessageEvent("message", {
            data: { type: "shougang-portal:open-my-upload" },
        }));
    });
}

function openKnowledgeFileFromPortalShell(payload: {
    spaceId: string;
    fileId: string;
    fileName?: string;
    folderId?: string;
    parent_id?: string;
    parentId?: string;
    openNonce?: string;
}) {
    act(() => {
        window.dispatchEvent(new MessageEvent("message", {
            data: {
                type: "shougang-portal:open-knowledge-file",
                ...payload,
            },
        }));
    });
}

function getPortalCategoryButton(scope: HTMLElement, label: string, selectedText: string) {
    return within(scope).getByRole("button", {
        name: `${label} 当前选择：${selectedText}`,
    });
}

function selectPortalSubcategory(
    scope: HTMLElement,
    label: string,
    selectedText: string,
    parentText: string,
    childText = parentText,
) {
    fireEvent.click(getPortalCategoryButton(scope, label, selectedText));
    const tree = within(scope).getByRole("tree", { name: label });
    fireEvent.click(within(tree).getByRole("button", { name: parentText }));
    const childButtons = within(tree).getAllByRole("button", { name: childText });
    fireEvent.click(childButtons[childButtons.length - 1]);
}

describe("PortalKnowledgeWorkbench", () => {
    beforeEach(() => {
        jest.clearAllMocks();
        mockSearchParams = "";
        mockSearchParamsListeners.clear();
        mockUseFileUpload.mockReturnValue(createMockFileUpload());
        mockUpdateFileTagsApi.mockResolvedValue(undefined);
        localStorage.removeItem("knowledge-view-mode");
        mockCreateSpaceConfirmResult = undefined;
        Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: {
                writeText: mockClipboardWriteText,
            },
        });
        mockClipboardWriteText.mockResolvedValue(undefined);
        mockConfirm.mockResolvedValue(true);
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: {},
            loading: false,
        });
        jest.mocked(getCreateSpaceOptionsApi).mockResolvedValue({
            canCreatePublic: true,
            canCreateDepartment: true,
            canCreateTeam: true,
            canCreatePersonal: true,
            departments: [],
            userGroups: [],
            defaultSpaceLevel: SpaceLevel.PERSONAL,
        } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue(makeGroupedSpaces() as any);
        jest.mocked(getSpacesByLevelApi).mockImplementation(resolveMockSpacesByLevel as any);
        jest.mocked(getPortalDiscoverableSpacesApi).mockResolvedValue([]);
        jest.mocked(getSpaceChildrenApi).mockImplementation(() => new Promise(() => undefined) as any);
        // 保留旧用例未提供路径接口时的失败回退，只在目录加载用例中配置响应。
        jest.mocked(getFolderParentPathApi).mockImplementation(() => { throw new Error("未配置父目录查询"); });
        jest.mocked(getPortalSpaceChildrenApi).mockImplementation(() => new Promise(() => undefined) as any);
        jest.mocked(getPortalSpaceFolderStatsApi).mockResolvedValue([] as any);
        jest.mocked(getSpaceFileCountApi).mockResolvedValue(0);
        jest.mocked(getSpaceFolderStatsApi).mockResolvedValue([] as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(importWebLinkApi).mockResolvedValue(makeFile("web-1", "网页链接", {
            type: FileType.MD,
        }) as any);
        jest.mocked(getSpaceTagsApi).mockResolvedValue([] as any);
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            preview_url: "/preview.md",
            original_url: "/origin.md",
        } as any);
        jest.mocked(getPortalFilePreviewApi).mockResolvedValue({
            preview_url: "/portal-preview.md",
            original_url: "/portal-origin.md",
            can_download: false,
        } as any);
        jest.mocked(getDepartmentFileViewStatusApi).mockResolvedValue({
            spaceId: "department-1",
            fileId: "department-file-1",
            status: "approval_required",
            contentAccess: "approval_required",
            canDownload: false,
            safeMetadata: { file_name: "部门制度.md" },
        } as any);
        jest.mocked(applyDepartmentFileViewApi).mockResolvedValue({
            spaceId: "department-1",
            fileId: "department-file-1",
            status: "pending",
            contentAccess: "approval_required",
            canDownload: false,
            instanceId: 901,
            safeMetadata: { file_name: "部门制度.md" },
        } as any);
        jest.mocked(getFileStatsApi).mockResolvedValue({ views: 0, downloads: 0 } as any);
        jest.mocked(updateFileEncoding).mockResolvedValue(makeFile("201", "后端开发.md", {
            fileEncoding: "RPT-PP-00000001",
        }) as any);
        jest.mocked(createSpaceApi).mockResolvedValue(makeSpace("personal-created", "新空间", {
            role: SpaceRole.CREATOR,
            spaceLevel: SpaceLevel.PERSONAL,
        }) as any);
        jest.mocked(downloadWatermarkedKnowledgeFileApi).mockResolvedValue(undefined);
        jest.mocked(batchDownloadApi).mockResolvedValue("/download.zip");
        jest.mocked(batchDeleteApi).mockResolvedValue(undefined as any);
        jest.mocked(batchRetryApi).mockResolvedValue(undefined as any);
        jest.mocked(checkSensitiveWordsApi).mockResolvedValue({
            has_violation: false,
            violated_texts: [],
        } as any);
        jest.mocked(listKnowledgeFolders).mockResolvedValue({ items: [], total: 0 } as any);
        jest.mocked(uploadFileToServerApi).mockResolvedValue({ file_path: "/tmp/uploaded.pdf" } as any);
        jest.mocked(addFilesApi).mockResolvedValue([] as any);
        jest.mocked(recommendUploadFoldersApi).mockResolvedValue({ items: [] } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockResolvedValue({
            items: [],
            activeCount: 0,
            waitingCount: 0,
            approximate: true,
            asOf: "2026-08-06T10:00:00Z",
        });
        jest.mocked(listPortalFavoritesApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(removePortalFavoriteApi).mockResolvedValue(undefined as any);
        jest.mocked(moveUploadedFileFolderApi).mockResolvedValue(makeFile("501", "测试文档.pdf") as any);
        jest.mocked(createFolderApi).mockResolvedValue(makeFile("folder-1", "上传文件夹", {
            type: FileType.FOLDER,
        }) as any);
        jest.mocked(getSimilarCandidatesApi).mockResolvedValue([] as any);
        jest.mocked(linkAsNewVersionApi).mockResolvedValue({ document_id: 1, new_version_no: 2 } as any);
        jest.mocked(submitShougangKnowledgeSpaceCreateApprovalApi).mockResolvedValue({
            decision: "pending",
            created: false,
            instance_id: 901,
            task_ids: [902],
        } as any);
        jest.mocked(getShougangFilePublishTargetSpacesApi).mockResolvedValue({
            data: [{ id: "public-target", name: "公共发布库", space_level: SpaceLevel.PUBLIC }],
            total: 1,
        } as any);
        jest.mocked(getShougangFilePublishLastTargetApi).mockResolvedValue({});
        jest.mocked(getShougangFilePublishTargetFoldersApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(getShougangFilePublishSimilarCandidatesApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(searchShougangFilePublishDocumentsApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(submitShougangFilePublishApprovalApi).mockResolvedValue({
            decision: "pending",
            created: false,
            instance_id: 903,
            task_ids: [904],
        } as any);
        mockCheckPermission.mockResolvedValue({ allowed: true });
        mockGetPublicSpaceFilePermissionsApi.mockResolvedValue([]);
        const { canOpenPermissionDialog } = jest.requireMock("~/api/permission");
        canOpenPermissionDialog.mockResolvedValue(true);
    });

    test("loads personal spaces first and requests collapsed groups only when opened", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const publicSpace = makeSpace("public-1", "公共空间01", { spaceLevel: SpaceLevel.PUBLIC });
        const teamSpace = makeSpace("team-1", "团队空间01", { spaceLevel: SpaceLevel.TEAM });

        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [publicSpace],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [favoriteSpace],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(getSpacesByLevelApi).toHaveBeenCalledWith(SpaceLevel.PERSONAL, { order_by: SpaceSortType.UPDATE_TIME });
        });
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.PUBLIC, { order_by: SpaceSortType.UPDATE_TIME });
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.DEPARTMENT, { order_by: SpaceSortType.UPDATE_TIME });
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.TEAM, { order_by: SpaceSortType.UPDATE_TIME });

        expect(getMineSpacesApi).not.toHaveBeenCalled();
        expect(getJoinedSpacesApi).not.toHaveBeenCalled();
        expect(getDepartmentSpacesApi).not.toHaveBeenCalled();

        const publicGroup = screen.getByTestId("space-group-public");

        expect(within(publicGroup).queryByText("公共空间01")).not.toBeInTheDocument();

        expect(screen.getByTestId("space-sidebar-title-icon")).toHaveAttribute(
            "src",
            "/assets/knowledge-portal/sidebar-title.png",
        );
        expect(screen.getByTestId("space-group-icon-public")).toBeInTheDocument();
        expect(screen.getByTestId("space-group-icon-department")).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "展开部门知识库" })).toBeInTheDocument();
        expect(screen.getByTestId("space-group-icon-team")).toBeInTheDocument();
        expect(screen.getByTestId("space-group-icon-personal")).toBeInTheDocument();
        await waitFor(() => expect(screen.getByTestId("space-row-icon-favorite-space")).toBeInTheDocument());

        fireEvent.click(within(publicGroup).getByRole("button", { name: "展开公共知识库" }));
        await waitFor(() => {
            expect(getSpacesByLevelApi).toHaveBeenCalledWith(SpaceLevel.PUBLIC, { order_by: SpaceSortType.SORT_WEIGHT });
        });
        await waitFor(() => expect(within(publicGroup).getByText("公共空间01")).toBeInTheDocument());
        expect(screen.getByRole("button", { name: "收起公共知识库" })).toBeInTheDocument();
    });

    test("ordinary users cannot discover department spaces without existing read permission", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-1", "炼钢部知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getPortalDiscoverableSpacesApi).mockResolvedValue([departmentSpace] as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        await waitFor(() => {
            expect(getSpacesByLevelApi).toHaveBeenCalledWith(
                SpaceLevel.DEPARTMENT,
                { order_by: SpaceSortType.SORT_WEIGHT },
            );
        });
        expect(screen.queryByTestId("space-row-department-1")).not.toBeInTheDocument();
        expect(getPortalDiscoverableSpacesApi).not.toHaveBeenCalled();
        expect(getPortalSpaceChildrenApi).not.toHaveBeenCalled();
        expect(applyDepartmentFileViewApi).not.toHaveBeenCalled();
    });

    test("ordinary members see readonly tags and share source after department file access is allowed", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-allowed-share", "接收知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
            ownerName: "接收部门",
        });
        const sharedFile = makeFile("share-allowed-1", "共享制度.md", {
            spaceId: "department-allowed-share",
            contentAccess: "allowed",
            canDownload: false,
            isDepartmentFile: false,
            entryType: "share",
            tags: [{ id: "8", name: "AI标签" }],
            size: 2048,
            version_no: 3,
            sourceDepartmentName: "来源部门",
            sourceSpaceId: "source-space",
            sourceSpaceName: "来源知识库",
            sourcePath: "来源知识库>源目录/共享制度.md",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sharedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });
        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-allowed-share");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "接收知识库" }));

        const workspace = await screen.findByTestId("portal-file-workspace");
        expect(within(workspace).getAllByText("AI标签").length).toBeGreaterThan(0);
        const sharedRow = await screen.findByTestId("file-tree-row-share-allowed-1");
        fireEvent.mouseEnter(sharedRow);
        await waitFor(() => {
            expect(within(sharedRow).queryByRole("button", { name: "发布" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "分享" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "编辑标签" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "重命名" })).not.toBeInTheDocument();
        });
        fireEvent.click(within(workspace).getByRole("button", { name: "打开共享制度.md" }));
        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "来源" }));
        const drawer = await screen.findByTestId("portal-info-drawer");

        expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
            space_id: "department-allowed-share",
        }));
        expect(getPortalSpaceChildrenApi).not.toHaveBeenCalledWith(expect.objectContaining({
            space_id: "department-allowed-share",
        }));
        expect(drawer).toHaveTextContent("分享文件");
        expect(drawer).toHaveTextContent("来源部门");
        expect(drawer).toHaveTextContent("来源知识库");
        expect(drawer).toHaveTextContent("来源知识库>源目录/共享制度.md");

        fireEvent.click(within(rail).getByRole("button", { name: "属性" }));
        expect(drawer).toHaveTextContent("2.0 KB");
        expect(drawer).toHaveTextContent("3.0");
    });

    test("department admins cannot edit or redistribute a shared entry without capability snapshot", async () => {
        const departmentSpace = makeSpace("department-admin-share", "接收知识库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const sharedFile = makeFile("share-admin-1", "共享制度.md", {
            spaceId: departmentSpace.id,
            entryType: "share",
            status: FileStatus.SUCCESS,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValueOnce(departmentSpace as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sharedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });

        renderWorkbench(`/knowledge-portal?spaceId=${departmentSpace.id}`);

        const sharedRow = await screen.findByTestId("file-tree-row-share-admin-1");
        fireEvent.mouseEnter(sharedRow);
        await waitFor(() => {
            expect(within(sharedRow).queryByRole("button", { name: "发布" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "分享" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "编辑标签" })).not.toBeInTheDocument();
            expect(within(sharedRow).queryByRole("button", { name: "重命名" })).not.toBeInTheDocument();
        });

        fireEvent.click(within(sharedRow).getByRole("button", { name: "打开共享制度.md" }));
        const actions = await screen.findByTestId("portal-document-actions");
        expect(within(actions).queryByRole("button", { name: "编辑标签" })).not.toBeInTheDocument();
    });

    test.each([
        [false, false],
        [true, true],
    ])(
        "share detail download follows preview capability (can_download=%s)",
        async (canDownload, shouldShowDownload) => {
            const departmentSpace = makeSpace("department-share-download", "接收知识库", {
                role: SpaceRole.ADMIN,
                spaceLevel: SpaceLevel.DEPARTMENT,
            });
            const sharedFile = makeFile("share-download-1", "共享制度.pdf", {
                spaceId: departmentSpace.id,
                entryType: "share",
                status: FileStatus.SUCCESS,
                capabilities: {
                    canView: true,
                    canPreview: true,
                    canDownload,
                    canMove: true,
                    canManageMembers: true,
                    canEditContent: false,
                    canPublish: false,
                    canShare: false,
                    canDelete: true,
                },
            });
            jest.mocked(getGroupedSpacesApi).mockResolvedValue({
                publicSpaces: [],
                departmentSpaces: [departmentSpace],
                teamSpaces: [],
                personalSpaces: [],
            } as any);
            jest.mocked(getSpaceInfoApi).mockResolvedValueOnce(departmentSpace as any);
            jest.mocked(getSpaceChildrenApi).mockResolvedValue({
                data: [sharedFile],
                page_size: 20,
                has_more: false,
                next_cursor: null,
            });
            jest.mocked(getFilePreviewApi).mockResolvedValue({
                preview_url: "/shared-preview.pdf",
                original_url: "/shared-origin.pdf",
                can_download: canDownload,
            } as any);

            renderWorkbench(`/knowledge-portal?spaceId=${departmentSpace.id}`);

            const sharedRow = await screen.findByTestId("file-tree-row-share-download-1");
            if (!canDownload) {
                fireEvent.mouseEnter(sharedRow);
                await waitFor(() => {
                    expect(within(sharedRow).queryByRole("button", { name: "下载" })).not.toBeInTheDocument();
                });
            }

            fireEvent.click(within(sharedRow).getByRole("button", { name: "打开共享制度.pdf" }));
            const actions = await screen.findByTestId("portal-document-actions");
            await waitFor(() => {
                const detailDownload = within(actions).queryByRole("button", { name: "下载" });
                if (shouldShowDownload) {
                    expect(detailDownload).toBeInTheDocument();
                } else {
                    expect(detailDownload).not.toBeInTheDocument();
                }
            });
        },
    );

    test("ordinary authorized department spaces use generic children and folder stats", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-1", "炼钢部知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            spaceId: "department-1",
            successFileNum: undefined,
            fileNum: undefined,
            processingFileNum: undefined,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });
        jest.mocked(getSpaceFolderStatsApi).mockResolvedValue([{
            folderId: "101",
            successFileNum: 5,
            fileNum: 5,
            visibleSuccessFileNum: 2,
            processingFileNum: 0,
        }] as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-1");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "炼钢部知识库" }));

        const folderRow = await screen.findByTestId("file-tree-row-101");
        await waitFor(() => {
            expect(getSpaceFolderStatsApi).toHaveBeenCalledWith({
                space_id: "department-1",
                folder_ids: ["101"],
            });
            expect(folderRow).toHaveTextContent(/5\s*\/\s*5/);
        });
        expect(getPortalSpaceFolderStatsApi).not.toHaveBeenCalledWith(expect.objectContaining({
            space_id: "department-1",
        }));
        expect(getPortalSpaceChildrenApi).not.toHaveBeenCalled();
    });

    test("department space managers keep the generic management file tree", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-admin-1", "炼钢部管理库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getPortalDiscoverableSpacesApi).mockResolvedValue([departmentSpace] as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [makeFile("failed-file-1", "解析失败文档.md", {
                spaceId: "department-admin-1",
                status: FileStatus.FAILED,
            })],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-admin-1");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "炼钢部管理库" }));

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "department-admin-1",
            }));
        });
        expect(getPortalSpaceChildrenApi).not.toHaveBeenCalledWith(expect.objectContaining({
            space_id: "department-admin-1",
        }));
        expect(await screen.findByText("解析失败文档.md")).toBeInTheDocument();
    });

    test("authorized department members see all generic file states and use the generic preview endpoint", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-allowed-1", "已授权部门库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const departmentFile = makeFile("department-file-allowed-1", "已授权制度.md", {
            spaceId: "department-allowed-1",
            isDepartmentFile: true,
        });
        const stateFiles = [
            makeFile("department-file-waiting-1", "排队中文档.md", {
                spaceId: "department-allowed-1",
                status: FileStatus.WAITING,
            }),
            makeFile("department-file-processing-1", "解析中文档.md", {
                spaceId: "department-allowed-1",
                status: FileStatus.PROCESSING,
            }),
            makeFile("department-file-failed-1", "解析失败文档.md", {
                spaceId: "department-allowed-1",
                status: FileStatus.FAILED,
            }),
            makeFile("department-file-success-1", "解析成功文档.md", {
                spaceId: "department-allowed-1",
                status: FileStatus.SUCCESS,
            }),
        ];
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [departmentFile, ...stateFiles],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-allowed-1");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "已授权部门库" }));
        const workspace = await screen.findByTestId("portal-file-workspace");
        expect(within(workspace).getByText("排队中文档.md")).toBeInTheDocument();
        expect(within(workspace).getByText("解析中文档.md")).toBeInTheDocument();
        expect(within(workspace).getByText("解析失败文档.md")).toBeInTheDocument();
        expect(within(workspace).getByText("解析成功文档.md")).toBeInTheDocument();
        fireEvent.click(within(workspace).getByRole("button", { name: "打开已授权制度.md" }));

        await waitFor(() => {
            expect(getFilePreviewApi).toHaveBeenCalledWith(
                "department-allowed-1",
                "department-file-allowed-1",
            );
        });
        expect(getPortalFilePreviewApi).not.toHaveBeenCalledWith(
            "department-allowed-1",
            "department-file-allowed-1",
        );
        expect(getDepartmentFileViewStatusApi).not.toHaveBeenCalled();
    });

    test("opens favorite source file with enriched detail metadata", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const sourceSpace = makeSpace("source-1", "源知识库", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const sourceFile = makeFile("301", "源文档.pdf", {
            type: FileType.PDF,
            spaceId: "source-1",
            fileEncoding: "SGGF-STD-PM-20260700000001",
            fileSubcategoryCode: "STD",
            tags: [{ id: 1, name: "制度" }],
            size: 2048,
            createdAt: "2026-07-08T09:10:11",
            updatedAt: "2026-07-09T10:11:12",
            user_name: "王工",
            updater_name: "李工",
            folderPath: "源知识库/制度",
            sourcePath: "源知识库>制度/源文档.pdf",
            sourceSpaceName: "源知识库",
            version_no: 2,
        });

        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [sourceSpace],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(listPortalFavoritesApi).mockResolvedValue({
            data: [{
                favoriteFileId: "fav-301",
                sourceSpaceId: "source-1",
                sourceFileId: "301",
                title: "源文档",
                fileName: "源文档.pdf",
                status: "valid",
                updatedAt: "2026-07-09T10:11:12",
            }],
            total: 1,
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sourceFile],
            page_size: 1,
            has_more: false,
            next_cursor: null,
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(sourceSpace as any);

        renderWorkbench();

        await waitFor(() => expect(screen.getByTestId("space-row-favorite-space")).toBeInTheDocument());
        fireEvent.click(within(screen.getByTestId("space-row-favorite-space")).getByRole("button", { name: "我的收藏" }));
        const favoriteRow = await screen.findByTestId("favorite-row");
        fireEvent.click(within(favoriteRow).getByRole("button", { name: "源文档" }));

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "source-1",
                file_ids: ["301"],
                page_size: 1,
            }));
        });

        const favoriteActions = await screen.findByTestId("portal-document-actions");
        fireEvent.click(within(favoriteActions).getByRole("button", { name: "下载" }));
        await waitFor(() => {
            expect(downloadWatermarkedKnowledgeFileApi).toHaveBeenCalledWith({
                spaceId: "source-1",
                fileId: "301",
                entryPoint: "bisheng_favorite",
                fallbackFileName: "源文档.pdf",
            });
        });

        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "侧边栏展开和关闭" }));
        const drawer = await screen.findByTestId("portal-info-drawer");
        await waitFor(() => {
            expect(drawer).toHaveTextContent("SGGF-STD-PM-20260700000001");
        });
        expect(drawer).toHaveTextContent("PM / 设备");
        expect(drawer).toHaveTextContent("制度");
        expect(drawer).toHaveTextContent("2.0");

        fireEvent.click(within(drawer).getByRole("tab", { name: "时间" }));
        expect(drawer).toHaveTextContent("2026-07-08 09:10:11");
        expect(drawer).toHaveTextContent("2026-07-09 10:11:12");

        fireEvent.click(within(drawer).getByRole("tab", { name: "来源" }));
        expect(drawer).toHaveTextContent("王工");
        expect(drawer).toHaveTextContent("李工");
        expect(drawer).toHaveTextContent("源知识库");
        expect(drawer).toHaveTextContent("源知识库>制度/源文档.pdf");
    });

    test("opens the knowledge space from the spaceId query and expands its group", async () => {
        const teamSpace = makeSpace("147", "团队空间147", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.TEAM,
        });
        jest.mocked(getSpaceInfoApi).mockResolvedValue(teamSpace as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);

        renderWorkbench("/knowledge-portal?spaceId=147");

        await waitFor(() => {
            expect(getSpaceInfoApi).toHaveBeenCalledWith("147");
            expect(getSpacesByLevelApi).toHaveBeenCalledWith(SpaceLevel.TEAM, { order_by: SpaceSortType.UPDATE_TIME });
        });
        await waitFor(() => {
            expect(screen.getByTestId("active-space-title")).toHaveTextContent("团队空间147");
        });
        expect(screen.getByRole("button", { name: "收起团队/科室知识库" })).toBeInTheDocument();
        expect(screen.queryByTestId("active-space-info-tooltip")).not.toBeInTheDocument();
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.PUBLIC, { order_by: SpaceSortType.UPDATE_TIME });
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.DEPARTMENT, { order_by: SpaceSortType.UPDATE_TIME });
    });

    test("stores the Lanhu portal icons as static assets", () => {
        const assetNames = [
            "sidebar-title.png",
            "knowledge-space.png",
            "knowledge-space-active.png",
            "create-knowledge-space.png",
            "group-public-collapsed.png",
            "group-public-expanded.png",
            "group-department-collapsed.png",
            "group-department-expanded.png",
            "group-team-collapsed.png",
            "group-team-expanded.png",
            "group-personal-collapsed.png",
            "group-personal-expanded.png",
            "folder-collapsed.png",
            "folder-expanded.png",
            "sidebar-collapse.png",
            "sidebar-expand.png",
        ];

        assetNames.forEach((assetName) => {
            const assetPath = path.join(__dirname, "../../../../public/assets/knowledge-portal", assetName);
            expect(readFileSync(assetPath).byteLength).toBeGreaterThan(0);
        });
    });

    test("uses Lanhu icons for collapsing and restoring the knowledge sidebar", async () => {
        const publicSpace = makeSpace("public-1", "公共空间01");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [publicSpace],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        await screen.findByTestId("space-group-public");
        expect(screen.getByTestId("space-sidebar-collapse-icon")).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "收起知识库侧栏" }));

        expect(screen.getByTestId("space-sidebar-expand-icon")).toBeInTheDocument();
    });

    test("shows loading state before grouped spaces finish loading", () => {
        jest.mocked(getGroupedSpacesApi).mockImplementation(() => new Promise(() => undefined) as any);

        renderWorkbench();

        expect(screen.getByText("正在加载知识库...")).toBeInTheDocument();
        expect(screen.queryByText("暂无可用知识库")).not.toBeInTheDocument();
    });

    test("keeps empty state when grouped API returns no spaces", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByText("暂无可用知识库")).toBeInTheDocument();
        });

        expect(screen.getAllByText("暂无知识库").length).toBeGreaterThan(0);
    });

    test("selects the clicked collapsed group first space when restoring the sidebar", async () => {
        const personalSpace = makeSpace("personal-1", "个人空间01", { spaceLevel: SpaceLevel.PERSONAL });
        const teamSpace = makeSpace("team-1", "团队空间01", { spaceLevel: SpaceLevel.TEAM });

        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [personalSpace],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByTestId("active-space-title")).toHaveTextContent("个人空间01");
        });
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.TEAM, { order_by: SpaceSortType.UPDATE_TIME });

        fireEvent.click(screen.getByRole("button", { name: "收起知识库侧栏" }));

        expect(screen.queryByText("公共知识库")).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "打开公共知识库分组" })).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "打开团队/科室知识库分组" })).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "打开团队/科室知识库分组" }));

        const teamGroup = screen.getByTestId("space-group-team");

        await waitFor(() => {
            expect(getSpacesByLevelApi).toHaveBeenCalledWith(SpaceLevel.TEAM, { order_by: SpaceSortType.UPDATE_TIME });
        });
        await waitFor(() => expect(within(teamGroup).getByText("团队空间01")).toBeInTheDocument());
        await waitFor(() => expect(screen.getByTestId("active-space-title")).toHaveTextContent("团队空间01"));
    });

    test("keeps current space when restoring an empty collapsed group", async () => {
        const personalSpace = makeSpace("personal-1", "个人空间01", { spaceLevel: SpaceLevel.PERSONAL });

        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByTestId("active-space-title")).toHaveTextContent("个人空间01");
        });

        fireEvent.click(screen.getByRole("button", { name: "收起知识库侧栏" }));
        fireEvent.click(screen.getByRole("button", { name: "打开团队/科室知识库分组" }));

        const teamGroup = screen.getByTestId("space-group-team");

        await waitFor(() => expect(within(teamGroup).getByText("暂无知识库")).toBeInTheDocument());
        expect(screen.getByTestId("active-space-title")).toHaveTextContent("个人空间01");
    });

    test("opens create drawer with the clicked group level and does not toggle the group", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByRole("button", { name: "新增公共知识库" })).toBeEnabled();
        });

        const publicGroup = screen.getByTestId("space-group-public");
        expect(within(publicGroup).queryByText("暂无知识库")).not.toBeInTheDocument();
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.PUBLIC, { order_by: SpaceSortType.UPDATE_TIME });

        fireEvent.click(screen.getByRole("button", { name: "新增公共知识库" }));

        expect(screen.getByTestId("create-space-drawer")).toHaveTextContent(`initial:${SpaceLevel.PUBLIC}`);
        expect(screen.getByRole("button", { name: "展开公共知识库" })).toBeInTheDocument();
        expect(getSpacesByLevelApi).not.toHaveBeenCalledWith(SpaceLevel.PUBLIC, { order_by: SpaceSortType.UPDATE_TIME });
    });

    test("opens create drawer with team level from team group create action", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamCreateButton = await screen.findByRole("button", { name: "新增团队/科室知识库" });
        expect(teamCreateButton).toBeEnabled();

        fireEvent.click(teamCreateButton);

        expect(screen.getByTestId("create-space-drawer")).toHaveTextContent(`initial:${SpaceLevel.TEAM}`);
    });

    test("submits create knowledge space approval with the selected group level", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "新增团队/科室知识库" }));
        expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("approvalReason:true");
        fireEvent.click(screen.getByRole("button", { name: "提交创建" }));

        await waitFor(() => {
            expect(submitShougangKnowledgeSpaceCreateApprovalApi).toHaveBeenCalledTimes(1);
        });
        const payload = jest.mocked(submitShougangKnowledgeSpaceCreateApprovalApi).mock.calls[0][0];
        expect(payload).toEqual({
            name: "新空间",
            description: "说明",
            auth_type: VisibilityType.APPROVAL,
            is_released: false,
            space_level: SpaceLevel.TEAM,
            department_id: undefined,
            auto_tag_enabled: false,
            auto_tag_library_id: null,
            reason: "申请创建团队知识库",
        });
        expect(payload).not.toHaveProperty("user_group_id");
        expect(payload).not.toHaveProperty("business_domain_codes");
        expect(createSpaceApi).not.toHaveBeenCalled();
        expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({ message: "已提交申请" }));
        await waitFor(() => {
            expect(mockCreateSpaceConfirmResult).toEqual({ showSuccess: false });
        });
    });

    test("个人知识库分组不展示新建入口（不能手动新建）", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const personalGroup = await screen.findByTestId("space-group-personal");
        // 个人库仅由系统按需自动创建：分组内不出现「新建知识库」行，标题旁也无「新增个人知识库」(+)
        expect(within(personalGroup).queryByRole("button", { name: "新建知识库" })).not.toBeInTheDocument();
        expect(within(personalGroup).queryByRole("button", { name: "新增个人知识库" })).not.toBeInTheDocument();
    });

    test("懒查询：加载知识库界面时不批量查询侧栏非当前空间的操作权限", async () => {
        const publicSpace = makeSpace("public-1", "公共空间01", { spaceLevel: SpaceLevel.PUBLIC });
        const teamSpace = makeSpace("team-1", "团队空间01", { spaceLevel: SpaceLevel.TEAM });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [publicSpace],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByTestId("active-space-title")).toHaveTextContent("公共空间01");
        });

        // 懒查询：加载时不再批量查询所有空间的操作权限。侧栏里未打开菜单、也非当前空间的
        // team-1 不应被请求（旧实现会把 public-1 与 team-1 一并批量查询）。
        expect(mockUseKnowledgeSpaceActionPermissions).toHaveBeenCalled();
        const requestedSpaceIds = mockUseKnowledgeSpaceActionPermissions.mock.calls
            .flatMap((call) => call[0] as string[]);
        expect(requestedSpaceIds).not.toContain("team-1");
    });

    test("公共知识库文件列表展示后批量升级文件和文件夹操作权限", async () => {
        const publicSpace = makeSpace("public-1", "公共空间01", {
            spaceLevel: SpaceLevel.PUBLIC,
        });
        const folder = makeFile("101", "公共目录", {
            type: FileType.FOLDER,
            spaceId: "public-1",
            successFileNum: 1,
            fileNum: 1,
        });
        const file = makeFile("201", "公共文件.md", {
            spaceId: "public-1",
            fileEncoding: "RPT-PP-00000001",
        });
        mockGetPublicSpaceFilePermissionsApi.mockResolvedValue([
            {
                fileId: "101",
                permissionIds: [
                    "rename_folder",
                    "download_folder",
                    "delete_folder",
                    "move_folder",
                    "manage_folder_relation",
                ],
            },
            {
                fileId: "201",
                permissionIds: ["rename_file", "download_file", "delete_file", "move_file", "manage_file_relation"],
            },
        ]);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(publicSpace as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [publicSpace],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=public-1");

        await screen.findByTestId("file-tree-row-101");
        await waitFor(() => {
            expect(mockGetPublicSpaceFilePermissionsApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "public-1",
                file_ids: ["101", "201"],
            }));
        });
        expect(mockCheckPermission.mock.calls.some(([objectType]) => (
            objectType === "folder" || objectType === "knowledge_file"
        ))).toBe(false);
        const { canOpenPermissionDialog } = jest.requireMock("~/api/permission");
        expect(canOpenPermissionDialog).not.toHaveBeenCalled();
    });

    test("hides create row under a group without create permission", async () => {
        jest.mocked(getCreateSpaceOptionsApi).mockResolvedValue({
            canCreatePublic: true,
            canCreateDepartment: true,
            canCreateTeam: false,
            canCreatePersonal: true,
            departments: [],
            userGroups: [],
            defaultSpaceLevel: SpaceLevel.PERSONAL,
        } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamGroup = screen.getByTestId("space-group-team");

        await waitFor(() => {
            expect(within(teamGroup).queryByRole("button", { name: "新建知识库" })).not.toBeInTheDocument();
        });
        expect(screen.getByRole("button", { name: "新增团队/科室知识库" })).toBeDisabled();
    });

    test("disables create action for groups without create permission", async () => {
        jest.mocked(getCreateSpaceOptionsApi).mockResolvedValue({
            canCreatePublic: true,
            canCreateDepartment: false,
            canCreateTeam: false,
            canCreatePersonal: true,
            departments: [],
            userGroups: [],
            defaultSpaceLevel: SpaceLevel.PERSONAL,
        } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamCreateButton = await screen.findByRole("button", { name: "新增团队/科室知识库" });
        expect(teamCreateButton).toBeDisabled();

        fireEvent.click(teamCreateButton);

        expect(screen.queryByTestId("create-space-drawer")).not.toBeInTheDocument();
    });

    test("disables department create action when department create permission is false", async () => {
        jest.mocked(getCreateSpaceOptionsApi).mockResolvedValue({
            canCreatePublic: true,
            canCreateDepartment: false,
            canCreateTeam: true,
            canCreatePersonal: true,
            departments: [],
            userGroups: [],
            defaultSpaceLevel: SpaceLevel.PERSONAL,
        } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const departmentGroup = screen.getByTestId("space-group-department");

        await waitFor(() => {
            expect(within(departmentGroup).queryByRole("button", { name: "新建知识库" })).not.toBeInTheDocument();
        });

        const departmentCreateButton = screen.getByRole("button", { name: "新增部门知识库" });
        expect(departmentCreateButton).toBeDisabled();

        fireEvent.click(departmentCreateButton);

        expect(screen.queryByTestId("create-space-drawer")).not.toBeInTheDocument();
    });

    test("shows permitted space menu actions without selecting the menu target", async () => {
        const publicSpace = makeSpace("public-1", "公共空间01", {
            spaceLevel: SpaceLevel.PUBLIC,
        });
        const teamSpace = makeSpace("team-1", "团队空间01", {
            spaceLevel: SpaceLevel.TEAM,
        });
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: {
                "team-1": ["edit_space", "manage_space_relation", "delete_space"],
            },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [publicSpace],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(screen.getByTestId("active-space-title")).toHaveTextContent("公共空间01");
        });

        fireEvent.click(screen.getByRole("button", { name: "展开团队/科室知识库" }));
        const teamRow = screen.getByTestId("space-row-team-1");
        fireEvent.click(within(teamRow).getByRole("button", { name: "更多团队空间01操作" }));

        expect(screen.getByTestId("active-space-title")).toHaveTextContent("公共空间01");
        expect(within(teamRow).getByRole("button", { name: "空间设置" })).toBeInTheDocument();
        expect(within(teamRow).getByRole("button", { name: "成员管理" })).toBeInTheDocument();
        expect(within(teamRow).getByRole("button", { name: "置顶空间" })).toBeInTheDocument();
        expect(within(teamRow).getByRole("button", { name: "删除空间" })).toBeInTheDocument();
        expect(within(teamRow).queryByRole("button", { name: "退出空间" })).not.toBeInTheDocument();
    });

    test("hides space settings and other edit actions for personal spaces in portal sidebar", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.CREATOR,
            spaceLevel: SpaceLevel.PERSONAL,
        });
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: {
                "personal-1": ["edit_space", "manage_space_relation", "delete_space"],
            },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);

        renderWorkbench();

        const personalRow = await screen.findByTestId("space-row-personal-1");

        expect(within(personalRow).queryByRole("button", { name: "更多我的技术文档操作" })).not.toBeInTheDocument();
        expect(within(personalRow).queryByRole("button", { name: "空间设置" })).not.toBeInTheDocument();
        expect(within(personalRow).queryByRole("button", { name: "成员管理" })).not.toBeInTheDocument();
        expect(within(personalRow).queryByRole("button", { name: "置顶空间" })).not.toBeInTheDocument();
        expect(within(personalRow).queryByRole("button", { name: "取消置顶" })).not.toBeInTheDocument();
        expect(within(personalRow).queryByRole("button", { name: "删除空间" })).not.toBeInTheDocument();
        expect(pinSpaceApi).not.toHaveBeenCalled();
    });

    test("opens space settings drawer with fetched space detail", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            spaceLevel: SpaceLevel.TEAM,
        });
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: {
                "team-1": ["edit_space"],
            },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(makeSpace("team-1", "团队空间详情", {
            spaceLevel: SpaceLevel.TEAM,
        }) as any);

        renderWorkbench();

        const teamRow = await screen.findByTestId("space-row-team-1");
        fireEvent.click(within(teamRow).getByRole("button", { name: "空间设置" }));

        await waitFor(() => {
            expect(getSpaceInfoApi).toHaveBeenCalledWith("team-1");
            expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("mode:edit");
            expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("editing:团队空间详情");
        });
    });

    test.each([
        ["系统管理员", { role: "admin" }, true],
        ["部门管理员", { role: "user", is_department_admin: true }, true],
        ["普通编辑者", { role: "user", is_department_admin: false }, false],
    ])("%s 编辑科室库时按授权开放改绑并提交组织", async (_label, user, canRebind) => {
        const clinic = makeSpace("clinic-1", "科室资料库", {
            spaceLevel: SpaceLevel.TEAM,
            isClinic: true,
            departmentId: 9,
            departmentName: "原科室",
        });
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: { "clinic-1": ["edit_space"] },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [clinic], personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(clinic as any);
        jest.mocked(updateSpaceApi).mockResolvedValue({ ...clinic, departmentId: canRebind ? 12 : 9 } as any);
        renderWorkbench("/knowledge-portal", user);
        fireEvent.click(await screen.findByRole("button", { name: "展开团队/科室知识库" }));
        const row = await screen.findByTestId("space-row-clinic-1");
        fireEvent.click(within(row).getByRole("button", { name: "空间设置" }));
        expect(await screen.findByTestId("create-space-drawer")).toHaveTextContent(`canEditDepartmentBinding:${canRebind}`);
        expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("editingDepartment:9");
        fireEvent.click(screen.getByRole("button", { name: "提交创建" }));
        await waitFor(() => expect(updateSpaceApi).toHaveBeenCalledTimes(1));
        if (canRebind) {
            expect(jest.mocked(updateSpaceApi).mock.calls[0][1]).toHaveProperty("department_id", 12);
        } else {
            expect(jest.mocked(updateSpaceApi).mock.calls[0][1]).not.toHaveProperty("department_id");
        }
    });

    test("系统管理员保存部门知识库设置时使用权威更新响应回显新部门", async () => {
        const departmentSpace = makeSpace("department-1", "部门空间01", {
            spaceLevel: SpaceLevel.DEPARTMENT,
            departmentId: 9,
            ownerName: "炼铁部",
        });
        const refreshedSpace = {
            ...departmentSpace,
            departmentId: 12,
            ownerName: "炼钢部",
        };
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: { "department-1": ["edit_space"] },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(departmentSpace as any);
        jest.mocked(updateSpaceApi).mockResolvedValue(refreshedSpace as any);

        renderWorkbench("/knowledge-portal", { role: "admin" });

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const row = await screen.findByTestId("space-row-department-1");
        fireEvent.click(within(row).getByRole("button", { name: "空间设置" }));
        expect(await screen.findByTestId("create-space-drawer")).toHaveTextContent(
            "canEditDepartmentBinding:true",
        );
        expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("isSystemAdmin:true");
        fireEvent.click(screen.getByRole("button", { name: "提交创建" }));

        await waitFor(() => expect(updateSpaceApi).toHaveBeenCalledTimes(1));
        expect(updateSpaceApi).toHaveBeenCalledWith("department-1", expect.objectContaining({
            department_id: 12,
        }));
        expect(jest.mocked(updateSpaceApi).mock.calls[0][1]).not.toHaveProperty("space_level");
        expect(getSpaceInfoApi).toHaveBeenCalledTimes(1);
        await waitFor(() => {
            expect(screen.getByTestId("create-space-drawer")).toHaveTextContent("editingDepartment:12");
        });
    });

    test("部门重绑遇到其他后端错误时保留设置抽屉并展示错误", async () => {
        const departmentSpace = makeSpace("department-1", "部门空间01", {
            spaceLevel: SpaceLevel.DEPARTMENT,
            departmentId: 9,
            ownerName: "炼铁部",
        });
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: { "department-1": ["edit_space"] },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(departmentSpace as any);
        jest.mocked(updateSpaceApi).mockRejectedValue(new Error("知识空间更新失败"));

        renderWorkbench("/knowledge-portal", { role: "admin" });

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const row = await screen.findByTestId("space-row-department-1");
        fireEvent.click(within(row).getByRole("button", { name: "空间设置" }));
        fireEvent.click(await screen.findByRole("button", { name: "提交创建" }));

        await waitFor(() => expect(mockCreateSpaceConfirmResult).toBe(false));
        expect(screen.getByTestId("create-space-drawer")).toBeInTheDocument();
        expect(mockShowToast).toHaveBeenCalledWith({
            message: "知识空间更新失败",
            severity: NotificationSeverity.ERROR,
        });
    });

    test("shows leave action for unsubscribable spaces without delete permission", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            canUnsubscribe: true,
            spaceLevel: SpaceLevel.TEAM,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamRow = await screen.findByTestId("space-row-team-1");

        expect(within(teamRow).queryByRole("button", { name: "删除空间" })).not.toBeInTheDocument();

        fireEvent.click(within(teamRow).getByRole("button", { name: "退出空间" }));

        await waitFor(() => {
            expect(unsubscribeSpaceApi).toHaveBeenCalledWith("team-1");
        });
    });

    test("does not delete a space when delete confirmation is cancelled", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            spaceLevel: SpaceLevel.TEAM,
        });
        mockConfirm.mockResolvedValue(false);
        mockUseKnowledgeSpaceActionPermissions.mockReturnValue({
            permissions: {
                "team-1": ["delete_space"],
            },
            loading: false,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamRow = await screen.findByTestId("space-row-team-1");
        fireEvent.click(within(teamRow).getByRole("button", { name: "删除空间" }));

        await waitFor(() => {
            expect(mockConfirm).toHaveBeenCalled();
        });
        expect(deleteSpaceApi).not.toHaveBeenCalled();
    });

    test("blocks pinning when a group already has five pinned spaces", async () => {
        const pinnedSpaces = Array.from({ length: 5 }, (_, index) => makeSpace(
            `team-pinned-${index}`,
            `团队置顶${index}`,
            { isPinned: true, spaceLevel: SpaceLevel.TEAM },
        ));
        const teamSpace = makeSpace("team-1", "团队空间01", {
            spaceLevel: SpaceLevel.TEAM,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [...pinnedSpaces, teamSpace],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        const teamRow = await screen.findByTestId("space-row-team-1");
        fireEvent.click(within(teamRow).getByRole("button", { name: "置顶空间" }));

        expect(pinSpaceApi).not.toHaveBeenCalled();
        expect(mockShowToast).toHaveBeenCalled();
    });

    test("renders the root file tree with checkboxes, statuses, and folder counts", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 7,
        });
        const file = makeFile("201", "后端开发.md", {
            status: FileStatus.SUCCESS,
        });
        const pendingFile = makeFile("202", "架构开发文档.pdf", {
            type: FileType.PDF,
            status: FileStatus.PROCESSING,
        });
        const noStatusFile = makeFile("203", "无状态文档.md", {
            status: undefined,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file, pendingFile, noStatusFile],
            total: 4,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");
        const noStatusRow = screen.getByTestId("file-tree-row-203");

        expect(within(folderRow).getByRole("checkbox", { name: "选择技术文档" })).toBeInTheDocument();
        expect(within(folderRow).getByText("(1/7)")).toBeInTheDocument();
        expect(within(fileRow).getByRole("checkbox", { name: "选择后端开发.md" })).toBeInTheDocument();
        expect(within(fileRow).getByText(/成功|Success/)).toBeInTheDocument();
        expect(screen.getAllByText("解析中").length).toBeGreaterThan(0);
        expect(within(noStatusRow).queryByText("成功")).not.toBeInTheDocument();
        expect(within(noStatusRow).queryByText("0/0")).not.toBeInTheDocument();
    });

    test("lazy loads missing folder stats for portal file rows", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: undefined,
            fileNum: undefined,
            processingFileNum: undefined,
        });
        let resolveStats: (value: any) => void = () => undefined;
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder],
            total: 1,
        } as any);
        jest.mocked(getSpaceFolderStatsApi).mockImplementation(() => new Promise((resolve) => {
            resolveStats = resolve;
        }) as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        expect(within(folderRow).getByRole("status", { name: "技术文档 文件夹数量加载中" })).toBeInTheDocument();
        expect(within(folderRow).queryByText("(0/0)")).not.toBeInTheDocument();
        expect(getSpaceFolderStatsApi).toHaveBeenCalledWith({
            space_id: "personal-1",
            folder_ids: ["101"],
        });

        await act(async () => {
            resolveStats([{
                folderId: "101",
                successFileNum: 2,
                fileNum: 5,
                visibleSuccessFileNum: 2,
                processingFileNum: 1,
            }]);
        });

        await waitFor(() => {
            expect(folderRow).toHaveTextContent(/2\s*\/\s*5/);
        });
    });

    test("applies selected status filters to portal folder stats", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const filteredFolder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: undefined,
            fileNum: undefined,
            processingFileNum: undefined,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => (
            params.file_status?.[0] === 2
                ? { data: [filteredFolder], total: 1 }
                : { data: [], total: 0 }
        ) as any);
        jest.mocked(getSpaceFolderStatsApi).mockResolvedValue([{
            folderId: "101",
            successFileNum: 1,
            fileNum: 1,
            visibleSuccessFileNum: 1,
            processingFileNum: 0,
        }] as any);

        renderWorkbench();

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                page_size: 20,
            }));
        });

        fireEvent.click(screen.getByRole("button", { name: "筛选" }));
        fireEvent.click(screen.getByRole("button", { name: "成功" }));

        await waitFor(() => {
            expect(getSpaceFolderStatsApi).toHaveBeenCalledWith({
                space_id: "personal-1",
                folder_ids: ["101"],
                file_status: [2],
            });
        });
    });

    test("renders empty file list fields with double dash placeholders", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "空字段文件夹", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 1,
            tags: [],
            fileEncoding: "",
            updatedAt: "",
        });
        const file = makeFile("201", "README", {
            size: undefined,
            tags: [],
            fileEncoding: "",
            updatedAt: "",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");

        expect(within(folderRow).getAllByText("--").length).toBeGreaterThanOrEqual(4);
        expect(within(fileRow).getAllByText("--").length).toBeGreaterThanOrEqual(5);
        expect(within(folderRow).queryByText("—")).not.toBeInTheDocument();
        expect(within(fileRow).queryByText("—")).not.toBeInTheDocument();
        expect(within(folderRow).queryByText(/NaN/)).not.toBeInTheDocument();
        expect(within(fileRow).queryByText(/NaN/)).not.toBeInTheDocument();
    });

    test("edits file classification columns from the portal file list", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 1,
        });
        const file = makeFile("201", "编码文档.pdf", {
            type: FileType.PDF,
            fileEncoding: "SGGF-STD-EM-20260600000001",
        });
        jest.mocked(updateFileEncoding)
            .mockResolvedValueOnce({ ...file, fileEncoding: "SGGF-RPT-EM-20260600000001" } as any)
            .mockResolvedValueOnce({ ...file, fileEncoding: "SGGF-RPT-PP-20260600000001" } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");
        const table = screen.getByTestId("portal-file-table");
        const columnHeaders = within(table).getAllByRole("columnheader");
        const headerTexts = columnHeaders.map((header) => header.textContent?.trim() || "");
        const headerIndex = (...labels: string[]) => headerTexts.findIndex((text) => labels.includes(text));
        const fileTypeIndex = headerIndex("文件分类");
        const tagIndex = headerIndex("标签", "Tag");
        const businessDomainIndex = headerIndex("业务域类型");
        const fileEncodingIndex = headerIndex("文件编码", "File Encoding");
        const fileTypeHeader = columnHeaders[fileTypeIndex];
        const fileSizeHeader = columnHeaders[headerIndex("文件大小", "File size")];
        const fileSizeHeaderContentTags = Array.from(fileSizeHeader?.querySelector("div")?.children ?? [])
            .map((element) => element.tagName.toLowerCase());

        expect(screen.getByText("业务域类型")).toBeInTheDocument();
        expect(fileTypeIndex).toBeLessThan(tagIndex);
        expect(businessDomainIndex).toBeGreaterThan(fileTypeIndex);
        expect(businessDomainIndex).toBeLessThan(tagIndex);
        expect(fileEncodingIndex).toBeGreaterThan(businessDomainIndex);
        expect(fileTypeHeader?.querySelector("img")).toBeNull();
        expect(fileSizeHeaderContentTags).toEqual(["span", "img"]);
        expect(within(folderRow).getAllByText("--").length).toBeGreaterThanOrEqual(3);
        expect(within(folderRow).queryByLabelText(/修改技术文档文件分类/)).not.toBeInTheDocument();
        const fileTypeButton = getPortalCategoryButton(fileRow, "修改编码文档.pdf文件分类", "标准规范 / --");
        const businessDomainSelect = within(fileRow).getByLabelText("修改编码文档.pdf业务域类型 当前业务域：EM") as HTMLSelectElement;
        expect(fileTypeButton).toBeInTheDocument();
        expect(businessDomainSelect).toHaveDisplayValue("EM / 能源");
        expect(Array.from(businessDomainSelect.options).map((option) => option.value)).not.toContain("");
        expect(within(fileRow).getByText("SGGF-STD-EM-20260600000001")).toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "编辑文件编码" })).not.toBeInTheDocument();
        expect(screen.queryByDisplayValue("SGGF-STD-EM-20260600000001")).not.toBeInTheDocument();

        fireEvent.click(fileTypeButton);
        expect(within(fileRow).getByRole("tree", { name: "修改编码文档.pdf文件分类" })).toBeInTheDocument();
        fireEvent.pointerDown(document.body);
        expect(within(fileRow).queryByRole("tree", { name: "修改编码文档.pdf文件分类" })).not.toBeInTheDocument();

        jest.mocked(getSpaceChildrenApi).mockClear();
        fireEvent.click(fileTypeHeader!);
        await act(async () => {
            await Promise.resolve();
            await Promise.resolve();
        });
        expect(getSpaceChildrenApi).not.toHaveBeenCalled();

        selectPortalSubcategory(fileRow, "修改编码文档.pdf文件分类", "标准规范 / --", "报告", "报告 / 报告");

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("personal-1", "201", "SGGF-RPT-EM-20260600000001", "RPT");
        });

        fireEvent.change(within(fileRow).getByLabelText("修改编码文档.pdf业务域类型 当前业务域：EM"), {
            target: { value: "PP" },
        });

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("personal-1", "201", "SGGF-RPT-PP-20260600000001");
        });
    });

    test("disables business domain select while file is processing in the portal file list", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "解析中文档.pdf", {
            type: FileType.PDF,
            status: FileStatus.PROCESSING,
            fileEncoding: "SGGF-STD-EM-20260600000001",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        const businessDomainSelect = within(fileRow).getByLabelText("修改解析中文档.pdf业务域类型 当前业务域：EM") as HTMLSelectElement;
        expect(businessDomainSelect).toHaveDisplayValue("EM / 能源");
        expect(businessDomainSelect).toBeDisabled();
    });

    test("uses the main work area as a full file list and covers it with preview until back", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "C0_2施肥对设施油桃生物学特性.pdf", {
            type: FileType.PDF,
            size: 236718,
            tags: [{ id: 1, name: "技术文档" }, { id: 2, name: "其他" }],
            fileEncoding: "SGGF-CAS-PP-2026060001",
            updatedAt: "2026-06-01T00:43:00",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        renderWorkbench();

        const workspace = await screen.findByTestId("portal-file-workspace");
        await waitFor(() => {
            expect(within(workspace).getByTestId("active-space-title")).toHaveTextContent("信息");
        });
        expect(within(workspace).getByTestId("portal-file-table")).toBeInTheDocument();
        expect(within(workspace).getByText("C0_2施肥对设施油桃生物学特性.pdf")).toBeInTheDocument();
        expect(within(workspace).getByText("SGGF-CAS-PP-2026060001")).toBeInTheDocument();
        const actions = within(workspace).getByTestId("portal-file-actions");
        expect(
            within(actions).getAllByRole("button").map((button) => button.getAttribute("aria-label")).filter(Boolean),
        ).toEqual([
            "上传",
            "网页链接",
            "在线创建文档",
            "新建文件夹",
            "筛选",
        ]);
        expect(within(workspace).queryByRole("button", { name: /新增|add|add new|com_knowledge\.add_new/i })).not.toBeInTheDocument();
        expect(within(workspace).queryByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).not.toBeInTheDocument();
        expect(within(workspace).queryByRole("button", { name: /分享|share|com_knowledge\.share/i })).not.toBeInTheDocument();
        expect(screen.queryByText("请选择一个文件")).not.toBeInTheDocument();
        expect(screen.queryByTestId("portal-tool-rail")).not.toBeInTheDocument();

        fireEvent.click(within(workspace).getByRole("button", { name: "打开C0_2施肥对设施油桃生物学特性.pdf" }));

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("C0_2施肥对设施油桃生物学特性.pdf");
        expect(screen.queryByTestId("portal-file-table")).not.toBeInTheDocument();

        fireEvent.click(within(preview).getByRole("button", { name: "返回文件列表" }));

        const restoredWorkspace = await screen.findByTestId("portal-file-workspace");
        expect(await within(restoredWorkspace).findByTestId("portal-file-table")).toBeInTheDocument();
        expect(screen.queryByTestId("portal-preview-page")).not.toBeInTheDocument();
    });

    test("opens a deep-linked portal file preview from query params", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            type: FileType.MD,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=personal-1&fileId=201");

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("后端开发.md");
        await waitFor(() => {
            expect(getFilePreviewApi).toHaveBeenCalledWith("personal-1", "201");
        });
    });

    test("opens a portal file from parent open-knowledge-file postMessage", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            type: FileType.MD,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench("/knowledge-portal");
        await screen.findByTestId("portal-file-workspace");

        openKnowledgeFileFromPortalShell({
            spaceId: "personal-1",
            fileId: "201",
            fileName: "后端开发.md",
            openNonce: "msg-1",
        });

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("后端开发.md");
        await waitFor(() => {
            expect(getFilePreviewApi).toHaveBeenCalledWith("personal-1", "201");
        });
    });

    test("opens a deep-linked portal file after the file list finishes loading", async () => {
        const personalSpace = makeSpace("118", "GR00011", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("345", "扁桃与桃光合作用特征的比较研究.pdf", {
            type: FileType.PDF,
            spaceId: "118",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockImplementation(() => new Promise(() => undefined) as any);

        renderWorkbench("/knowledge-portal?spaceId=118&fileId=345");

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("扁桃与桃光合作用特征的比较研究.pdf");
        await waitFor(() => {
            expect(getFilePreviewApi).toHaveBeenCalledWith("118", "345");
        });
    });

    test("uses the portal content gate for a deep-linked department file granted by approval", async () => {
        const departmentSpace = makeSpace("department-approval", "审批部门库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(departmentSpace as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockRejectedValue(new Error("generic permission denied"));
        jest.mocked(getPortalFilePreviewApi).mockResolvedValue({
            preview_url: "/approved-preview.pdf",
            original_url: "/approved-origin.pdf",
            can_download: false,
        } as any);

        renderWorkbench(
            "/knowledge-portal?spaceId=department-approval&fileId=approved-file&fileName=%E5%AE%A1%E6%89%B9%E9%80%9A%E8%BF%87%E6%96%87%E4%BB%B6.pdf",
        );

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("审批通过文件.pdf");
        await waitFor(() => {
            expect(getPortalFilePreviewApi).toHaveBeenCalledWith(
                "department-approval",
                "approved-file",
            );
        });
        expect(getFilePreviewApi).not.toHaveBeenCalledWith(
            "department-approval",
            "approved-file",
        );
        expect(within(await screen.findByTestId("portal-document-actions"))
            .queryByRole("button", { name: "下载" }))
            .not.toBeInTheDocument();
    });

    test("does not expose the default favorite space while restoring a deep-linked public file", async () => {
        const originalParent = window.parent;
        const parentWindow = { postMessage: jest.fn() };
        Object.defineProperty(window, "parent", {
            configurable: true,
            value: parentWindow,
        });
        try {
            const favoriteSpace = makeDefaultFavoriteSpace();
            const publicSpace = makeSpace("public-1", "公共空间01", {
                role: SpaceRole.ADMIN,
                spaceLevel: SpaceLevel.PUBLIC,
            });
            const file = makeFile("201", "公共文件.md", {
                type: FileType.MD,
                spaceId: "public-1",
            });
            let resolveSpaceInfo: (value: typeof publicSpace) => void = () => undefined;
            const spaceInfoPending = new Promise<typeof publicSpace>((resolve) => {
                resolveSpaceInfo = resolve;
            });
            jest.mocked(getGroupedSpacesApi).mockResolvedValue({
                publicSpaces: [publicSpace],
                departmentSpaces: [],
                teamSpaces: [],
                personalSpaces: [favoriteSpace],
            } as any);
            // Delay preferred-space lookup: personal list must not fall back to 我的收藏 first.
            jest.mocked(getSpaceInfoApi).mockImplementation(() => spaceInfoPending as any);
            jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => (
                params.space_id === "public-1"
                    ? { data: [file], total: 1 }
                    : { data: [], total: 0 }
            ) as any);
            jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
                data: [file],
                total: 1,
            } as any);

            renderWorkbench("/knowledge-portal?spaceId=public-1&fileId=201&fileName=%E5%85%AC%E5%85%B1%E6%96%87%E4%BB%B6.md");

            // Personal list resolves first; preferred getSpaceInfo is still pending.
            await waitFor(() => {
                expect(getSpacesByLevelApi).toHaveBeenCalledWith(
                    SpaceLevel.PERSONAL,
                    { order_by: SpaceSortType.UPDATE_TIME },
                );
            });
            await act(async () => {
                await Promise.resolve();
            });
            // Must not fall back to 我的收藏 while the deep-link preferred space is unresolved.
            expect(getSpaceChildrenApi).not.toHaveBeenCalledWith(expect.objectContaining({
                space_id: "favorite-space",
            }));
            expect(screen.queryByTestId("portal-favorites-panel")).not.toBeInTheDocument();

            await act(async () => {
                resolveSpaceInfo(publicSpace);
            });

            const preview = await screen.findByTestId("portal-preview-page");
            expect(preview).toHaveTextContent("公共文件.md");
            expect(getSpaceChildrenApi).not.toHaveBeenCalledWith(expect.objectContaining({
                space_id: "favorite-space",
            }));
            await waitFor(() => {
                expect(parentWindow.postMessage).toHaveBeenCalledWith(
                    expect.objectContaining({
                        type: "shougang-portal:knowledge-location",
                        spaceId: "public-1",
                        fileId: "201",
                        fileName: "公共文件.md",
                    }),
                    "*",
                );
            });
            const messages = parentWindow.postMessage.mock.calls.map(([payload]) => payload);
            expect(messages).not.toContainEqual(expect.objectContaining({
                spaceId: "favorite-space",
            }));

            fireEvent.click(within(screen.getByTestId("space-row-favorite-space")).getByRole("button", { name: "我的收藏" }));

            await waitFor(() => {
                expect(screen.getByTestId("portal-favorites-panel")).toBeInTheDocument();
            });
        } finally {
            Object.defineProperty(window, "parent", {
                configurable: true,
                value: originalParent,
            });
        }
    });

    test("opens tag-review deep link to an out-of-sidebar personal space via getSpaceInfo", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const externalPersonalSpace = makeSpace("165", "gzx0169的知识库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.PERSONAL,
        });
        const targetFile = makeFile("1485", "README_文件清单.txt", {
            type: FileType.OTHER,
            spaceId: "165",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(externalPersonalSpace as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => (
            params.space_id === "165"
                ? { data: [targetFile], total: 1 }
                : { data: [], total: 0 }
        ) as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [targetFile],
            total: 1,
        } as any);

        renderWorkbench(
            "/knowledge-portal?spaceId=165&fileId=1485&fileName=README_%E6%96%87%E4%BB%B6%E6%B8%85%E5%8D%95.txt",
        );

        await waitFor(() => {
            expect(getSpaceInfoApi).toHaveBeenCalledWith("165");
        });

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("README_文件清单.txt");
        // Preview-only: sidebar stays on 我的收藏, not the foreign personal space.
        expect(await screen.findByTestId("space-row-favorite-space")).toBeInTheDocument();
        expect(screen.queryByTestId("space-row-165")).not.toBeInTheDocument();
        expect(getSpaceChildrenApi).not.toHaveBeenCalledWith(expect.objectContaining({
            space_id: "165",
            parent_id: expect.anything(),
        }));
        await waitFor(() => {
            expect(getPortalFilePreviewApi).toHaveBeenCalledWith("165", "1485");
        });
        expect(getFilePreviewApi).not.toHaveBeenCalledWith("165", "1485");
    });

    test("opens a deep-linked portal folder from query params", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "制度文件", {
            type: FileType.FOLDER,
            spaceId: "personal-1",
        });
        const childFile = makeFile("201", "文件夹文档.md", {
            spaceId: "personal-1",
            parentId: "101",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => (
            params.parent_id === "101"
                ? { data: [childFile], total: 1 }
                : { data: [folder], total: 1 }
        ) as any);

        renderWorkbench("/knowledge-portal?spaceId=personal-1&folderId=101&folderName=%E5%88%B6%E5%BA%A6%E6%96%87%E4%BB%B6");

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                parent_id: "101",
            }));
        });
        expect(await screen.findByText("文件夹文档.md")).toBeInTheDocument();
    });

    test("deep-link open with folderId returns to the full folder list (not search single-file)", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "制度文件", {
            type: FileType.FOLDER,
            spaceId: "personal-1",
        });
        const targetFile = makeFile("201", "目标文档.md", {
            type: FileType.MD,
            spaceId: "personal-1",
            parentId: "101",
        });
        const siblingFile = makeFile("202", "同目录其它.md", {
            type: FileType.MD,
            spaceId: "personal-1",
            parentId: "101",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => (
            params.parent_id === "101"
                ? { data: [targetFile, siblingFile], total: 2 }
                : { data: [folder], total: 1 }
        ) as any);
        // Slow-path search must not leave the UI stuck showing only the matched file.
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [targetFile],
            total: 1,
        } as any);

        renderWorkbench(
            "/knowledge-portal?spaceId=personal-1&folderId=101&fileId=201&fileName=%E7%9B%AE%E6%A0%87%E6%96%87%E6%A1%A3.md",
        );

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("目标文档.md");
        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                parent_id: "101",
            }));
        });

        fireEvent.click(within(preview).getByRole("button", { name: "返回文件列表" }));

        const restoredWorkspace = await screen.findByTestId("portal-file-workspace");
        expect(await within(restoredWorkspace).findByTestId("portal-file-table")).toBeInTheDocument();
        expect(await within(restoredWorkspace).findByText("目标文档.md")).toBeInTheDocument();
        expect(within(restoredWorkspace).getByText("同目录其它.md")).toBeInTheDocument();
        expect(screen.queryByTestId("portal-preview-page")).not.toBeInTheDocument();
    });

    test("tag-review deep-link keeps folder children when a late root refresh finishes during preview", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "制度文件", {
            type: FileType.FOLDER,
            spaceId: "personal-1",
        });
        const targetFile = makeFile("201", "目标文档.md", {
            type: FileType.MD,
            spaceId: "personal-1",
            parentId: "101",
        });
        const siblingFile = makeFile("202", "同目录其它.md", {
            type: FileType.MD,
            spaceId: "personal-1",
            parentId: "101",
        });
        let resolveRoot: (value: { data: typeof folder[]; total: number }) => void = () => undefined;
        const rootPending = new Promise<{ data: typeof folder[]; total: number }>((resolve) => {
            resolveRoot = resolve;
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => {
            if (params.parent_id === "101") {
                return { data: [targetFile, siblingFile], total: 2 };
            }
            // First root load hangs so folder navigate wins; late resolve used to wipe children.
            return rootPending;
        });
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [targetFile],
            total: 1,
        } as any);

        renderWorkbench(
            "/knowledge-portal?spaceId=personal-1&folderId=101&fileId=201&fileName=%E7%9B%AE%E6%A0%87%E6%96%87%E6%A1%A3.md",
        );

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("目标文档.md");
        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                parent_id: "101",
            }));
        });

        await act(async () => {
            resolveRoot({ data: [folder], total: 1 });
        });

        // Preview must not be auto-dismissed just because the row is not in the root listing yet.
        expect(screen.getByTestId("portal-preview-page")).toBeInTheDocument();

        fireEvent.click(within(preview).getByRole("button", { name: "返回文件列表" }));

        const restoredWorkspace = await screen.findByTestId("portal-file-workspace");
        expect(await within(restoredWorkspace).findByText("目标文档.md")).toBeInTheDocument();
        expect(within(restoredWorkspace).getByText("同目录其它.md")).toBeInTheDocument();
    });

    test("tag-review postMessage accepts parent_id and navigates into the folder before preview", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const targetFile = makeFile("201", "目标文档.md", {
            type: FileType.MD,
            spaceId: "personal-1",
            parentId: "101",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(async (params: any) => {
            if (params.parent_id === "101") {
                return { data: [targetFile], total: 1 };
            }
            return { data: [], total: 0 };
        });
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [targetFile],
            total: 1,
        } as any);

        renderWorkbench("/knowledge-portal");
        await screen.findByTestId("portal-file-workspace");

        openKnowledgeFileFromPortalShell({
            spaceId: "personal-1",
            fileId: "201",
            fileName: "目标文档.md",
            parent_id: "101",
            openNonce: "tag-review-parent-id",
        });

        const preview = await screen.findByTestId("portal-preview-page");
        expect(preview).toHaveTextContent("目标文档.md");
        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                parent_id: "101",
            }));
        });
    });

    test("formats table update times as full date time without relative labels", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const today = new Date();
        today.setHours(9, 5, 0, 0);
        const yesterday = new Date(today);
        yesterday.setDate(today.getDate() - 1);
        yesterday.setHours(17, 45, 0, 0);
        const todayFile = makeFile("201", "今日文档.md", {
            updatedAt: toLocalDateTimeInput(today),
        });
        const yesterdayFile = makeFile("202", "昨日文档.md", {
            updatedAt: toLocalDateTimeInput(yesterday),
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [todayFile, yesterdayFile],
            total: 2,
        } as any);

        renderWorkbench();

        const workspace = await screen.findByTestId("portal-file-workspace");
        await waitFor(() => {
            expect(within(workspace).getByTestId("portal-file-table")).toBeInTheDocument();
        });
        expect(within(workspace).getByText(formatLocalDateTime(today))).toBeInTheDocument();
        expect(within(workspace).getByText(formatLocalDateTime(yesterday))).toBeInTheDocument();
        expect(within(workspace).queryByText(/今天|昨天/)).not.toBeInTheDocument();
    });

    test("formats card update times as full date time without compact dates", async () => {
        class MockResizeObserver {
            observe = jest.fn();
            unobserve = jest.fn();
            disconnect = jest.fn();
        }
        Object.defineProperty(window, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        Object.defineProperty(global, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        localStorage.setItem("knowledge-view-mode", "card");
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const yesterday = new Date();
        yesterday.setDate(yesterday.getDate() - 1);
        yesterday.setHours(17, 45, 0, 0);
        const file = makeFile("201", "平铺昨日文档.md", {
            updatedAt: toLocalDateTimeInput(yesterday),
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        renderWorkbench();

        const fileName = await screen.findByText("平铺昨日文档.md");
        const fileCard = fileName.closest(".group");
        expect(fileCard).not.toBeNull();
        expect(fileCard).toHaveTextContent(formatLocalDateTime(yesterday));
    });

    test("opens Bisheng knowledge AI assistant with the current folder context", async () => {
        const personalSpace = makeSpace("personal-1", "信息", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "CS11", {
            type: FileType.FOLDER,
            successFileNum: 3,
            fileNum: 3,
        });
        const rectSpy = jest.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
            x: 0,
            y: 0,
            width: 1280,
            height: 720,
            top: 0,
            left: 0,
            right: 1280,
            bottom: 720,
            toJSON: () => ({}),
        } as DOMRect);
        const originalResizeObserver = global.ResizeObserver;
        class MockResizeObserver {
            observe = jest.fn();
            disconnect = jest.fn();
        }
        (global as any).ResizeObserver = MockResizeObserver;

        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation((params: any) => Promise.resolve({
            data: params?.parent_id === "101" ? [] : [folder],
            total: params?.parent_id === "101" ? 0 : 1,
        }) as any);

        try {
            renderWorkbench();

            const workspace = await screen.findByTestId("portal-file-workspace");
            fireEvent.click(await within(workspace).findByRole("button", { name: "打开CS11" }));

            await waitFor(() => {
                expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                    space_id: "personal-1",
                    parent_id: "101",
                }));
            });

            fireEvent.click(within(workspace).getByRole("button", { name: /AI 助手|ai assistant|com_knowledge\.ai_assistant/i }));

            const panel = await screen.findByTestId("knowledge-ai-panel");
            expect(panel).toHaveTextContent("space:personal-1");
            expect(panel).toHaveTextContent("folder:101");
            expect(panel).toHaveTextContent("context:文件夹");
            expect(mockShowToast).not.toHaveBeenCalledWith(expect.objectContaining({ message: "暂未开放" }));

            fireEvent.click(within(panel).getByRole("button", { name: "关闭知识AI" }));
            await waitFor(() => {
                expect(screen.queryByTestId("knowledge-ai-panel")).not.toBeInTheDocument();
            });
        } finally {
            rectSpy.mockRestore();
            if (originalResizeObserver) {
                global.ResizeObserver = originalResizeObserver;
            } else {
                delete (global as any).ResizeObserver;
            }
        }
    });

    test("shows publish action for a successful team space file and submits approval", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.TEAM,
        });
        const file = makeFile("301", "制度.pdf", {
            type: FileType.PDF,
            status: FileStatus.SUCCESS,
            spaceId: "team-1",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-301");
        fireEvent.mouseEnter(fileRow);
        await waitFor(() => {
            expect(within(fileRow).getByRole("button", { name: "发布" })).toBeInTheDocument();
        });
        fireEvent.click(within(fileRow).getByRole("button", { name: "发布" }));

        expect(await screen.findByText("发布文件")).toBeInTheDocument();
        await waitFor(() => {
            expect(getShougangFilePublishTargetSpacesApi).toHaveBeenCalledWith("team-1", "301");
        });
        await waitFor(() => {
            expect(screen.getByRole("button", { name: "提交申请" })).toBeEnabled();
        });
        fireEvent.click(screen.getByRole("button", { name: "提交申请" }));

        await waitFor(() => {
            expect(submitShougangFilePublishApprovalApi).toHaveBeenCalledWith({
                source_space_id: "team-1",
                source_file_id: "301",
                target_space_id: "public-target",
                target_folder_id: null,
                target_document_id: null,
                target_file_id: null,
                reason: undefined,
            });
        });
    });

    test("shows publish action for a successful business domain space file", async () => {
        const departmentSpace = makeSpace("department-1", "业务域空间01", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const file = makeFile("302", "业务制度.pdf", {
            type: FileType.PDF,
            status: FileStatus.SUCCESS,
            spaceId: "department-1",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-302");
        fireEvent.mouseEnter(fileRow);
        await waitFor(() => {
            expect(within(fileRow).getByRole("button", { name: "发布" })).toBeInTheDocument();
        });
        fireEvent.click(within(fileRow).getByRole("button", { name: "发布" }));

        expect(await screen.findByText("发布文件")).toBeInTheDocument();
        await waitFor(() => {
            expect(getShougangFilePublishTargetSpacesApi).toHaveBeenCalledWith("department-1", "302");
        });
    });

    test.each([
        ["公共知识库", SpaceLevel.PUBLIC, true, false],
        ["部门知识库", SpaceLevel.DEPARTMENT, true, true],
        ["无分享权限的部门知识库", SpaceLevel.DEPARTMENT, false, false],
        ["团队知识库", SpaceLevel.TEAM, true, false],
        ["科室知识库", SpaceLevel.TEAM_KS, true, false],
        ["个人知识库", SpaceLevel.PERSONAL, true, false],
    ])("%s文件分享入口仅在部门层级且有权限时展示", async (_label, spaceLevel, canShare, expectedVisible) => {
        const space = makeSpace(`${spaceLevel}-1`, `${_label}01`, {
            role: SpaceRole.ADMIN,
            spaceLevel,
        });
        const file = makeFile("303", "可分享制度.pdf", {
            type: FileType.PDF,
            status: FileStatus.SUCCESS,
            spaceId: space.id,
            capabilities: {
                canShare,
            },
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: spaceLevel === SpaceLevel.PUBLIC ? [space] : [],
            departmentSpaces: spaceLevel === SpaceLevel.DEPARTMENT ? [space] : [],
            teamSpaces: [SpaceLevel.TEAM, SpaceLevel.TEAM_KS].includes(spaceLevel) ? [space] : [],
            personalSpaces: spaceLevel === SpaceLevel.PERSONAL ? [space] : [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(space as any);

        renderWorkbench(`/knowledge-portal?spaceId=${space.id}`);

        const fileRow = await screen.findByTestId("file-tree-row-303");
        fireEvent.mouseEnter(fileRow);

        if (expectedVisible) {
            expect(within(fileRow).getByRole("button", { name: "分享" })).toBeInTheDocument();
        } else {
            expect(within(fileRow).queryByRole("button", { name: "分享" })).not.toBeInTheDocument();
        }
    });

    test("uses the live delete permission when a share capability snapshot is stale", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const handleDeleteFile = jest.fn();
        mockUseFileUpload.mockReturnValue(createMockFileUpload({ handleDeleteFile }));
        const departmentSpace = makeSpace("department-delete-share", "接收知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const sharedFile = makeFile("310", "共享制度.pdf", {
            type: FileType.PDF,
            spaceId: departmentSpace.id,
            entryType: "share",
            capabilities: {
                canDelete: false,
                canMove: true,
                canManageMembers: true,
            },
        });
        mockCheckPermission.mockResolvedValue({ allowed: true });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sharedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-delete-share");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "接收知识库" }));
        const shareRow = await screen.findByTestId("file-tree-row-310");
        fireEvent.mouseEnter(shareRow);
        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_file",
                "310",
                "can_delete",
                "delete_file",
                expect.anything(),
            );
        });
        const shareButtons = within(shareRow).getAllByRole("button");
        fireEvent.click(shareButtons[shareButtons.length - 1]);
        fireEvent.click(await screen.findByText(/删除|delete|com_knowledge\.delete/i));
        await waitFor(() => {
            expect(handleDeleteFile).toHaveBeenCalledWith("310");
        });
    });

    test("失效分发文件灰显且只保留本地删除动作", async () => {
        const departmentSpace = makeSpace("department-invalid", "接收知识库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const invalidFile = makeFile("319", "已失效制度.pdf", {
            type: FileType.PDF,
            spaceId: departmentSpace.id,
            entryType: "publish",
            entryStatus: "invalid",
            distributionInvalidReason: "manager_space_deleted",
            capabilities: {
                canView: false,
                canPreview: false,
                canDownload: false,
                canMove: false,
                canManageMembers: false,
                canEditContent: false,
                canPublish: false,
                canShare: false,
                canDelete: true,
            },
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [invalidFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });
        jest.mocked(getSpaceInfoApi).mockResolvedValue(departmentSpace as any);

        renderWorkbench(`/knowledge-portal?spaceId=${departmentSpace.id}`);

        const row = await screen.findByTestId("file-tree-row-319");
        expect(within(row).getByText("已失效：原管理知识库已删除")).toBeInTheDocument();
        fireEvent.click(within(row).getByText("已失效制度.pdf"));
        expect(getPortalFilePreviewApi).not.toHaveBeenCalled();
        fireEvent.mouseEnter(row);
        const buttons = within(row).getAllByRole("button");
        fireEvent.click(buttons[buttons.length - 1]);
        await waitFor(() => expect(screen.getByRole("button", { name: "com_knowledge.delete" })).toBeInTheDocument());
        expect(screen.queryByText("分享")).not.toBeInTheDocument();
        expect(screen.queryByText("发布")).not.toBeInTheDocument();
        expect(screen.queryByText("权限管理")).not.toBeInTheDocument();
    });

    test("原文件删除导致的失效入口显示对应原因", async () => {
        const departmentSpace = makeSpace("department-file-invalid", "接收知识库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const invalidFile = makeFile("320", "原文件已删除制度.pdf", {
            type: FileType.PDF,
            spaceId: departmentSpace.id,
            entryType: "share",
            entryStatus: "invalid",
            distributionInvalidReason: "manager_file_deleted",
            capabilities: {
                canView: false,
                canPreview: false,
                canDownload: false,
                canMove: false,
                canManageMembers: false,
                canEditContent: false,
                canPublish: false,
                canShare: false,
                canDelete: true,
            },
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [invalidFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });
        jest.mocked(getSpaceInfoApi).mockResolvedValue(departmentSpace as any);

        renderWorkbench(`/knowledge-portal?spaceId=${departmentSpace.id}`);

        const row = await screen.findByTestId("file-tree-row-320");
        expect(within(row).getByText("已失效：原文件已删除")).toBeInTheDocument();
    });

    test("再次发布留下的旧卡片显示已被新发布替代", async () => {
        const personalSpace = makeSpace("personal-superseded", "个人知识库", {
            role: SpaceRole.ADMIN,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const invalidFile = makeFile("321", "报告.doc", {
            type: FileType.PDF,
            spaceId: personalSpace.id,
            entryType: "publish",
            entryStatus: "invalid",
            distributionInvalidReason: "superseded_by_newer_publish",
            capabilities: {
                canView: false,
                canPreview: false,
                canDownload: false,
                canMove: false,
                canManageMembers: false,
                canEditContent: false,
                canPublish: false,
                canShare: false,
                canDelete: true,
            },
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [personalSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [invalidFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });
        jest.mocked(getSpaceInfoApi).mockResolvedValue(personalSpace as any);

        renderWorkbench(`/knowledge-portal?spaceId=${personalSpace.id}`);

        expect(await screen.findByText("已失效：已被新的发布替代")).toBeInTheDocument();
    });

    test("keeps share deletion hidden when the live delete permission is denied", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const departmentSpace = makeSpace("department-delete-denied", "接收知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const sharedFile = makeFile("312", "共享制度.pdf", {
            type: FileType.PDF,
            spaceId: departmentSpace.id,
            entryType: "share",
            capabilities: {
                canDelete: false,
                canMove: true,
                canManageMembers: true,
            },
        });
        mockCheckPermission.mockResolvedValue({ allowed: false });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sharedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-delete-denied");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "接收知识库" }));
        const shareRow = await screen.findByTestId("file-tree-row-312");
        fireEvent.mouseEnter(shareRow);
        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_file",
                "312",
                "can_delete",
                "delete_file",
                expect.anything(),
            );
        });
        const shareButtons = within(shareRow).getAllByRole("button");
        fireEvent.click(shareButtons[shareButtons.length - 1]);
        expect(screen.queryByText(/删除|delete|com_knowledge\.delete/i)).not.toBeInTheDocument();
    });

    test("uses the live delete permission when a publish capability snapshot is stale", async () => {
        const favoriteSpace = makeDefaultFavoriteSpace();
        const handleDeleteFile = jest.fn();
        mockUseFileUpload.mockReturnValue(createMockFileUpload({ handleDeleteFile }));
        const departmentSpace = makeSpace("department-delete-publish", "接收知识库", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.DEPARTMENT,
        });
        const publishedFile = makeFile("311", "发布制度.pdf", {
            type: FileType.PDF,
            spaceId: departmentSpace.id,
            entryType: "publish",
            capabilities: {
                canDelete: false,
                canMove: true,
                canManageMembers: true,
            },
        });
        mockCheckPermission.mockResolvedValue({ allowed: true });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [departmentSpace],
            teamSpaces: [],
            personalSpaces: [favoriteSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [publishedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        });

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "展开部门知识库" }));
        const departmentRow = await screen.findByTestId("space-row-department-delete-publish");
        fireEvent.click(within(departmentRow).getByRole("button", { name: "接收知识库" }));
        const publishRow = await screen.findByTestId("file-tree-row-311");
        fireEvent.mouseEnter(publishRow);
        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_file",
                "311",
                "can_delete",
                "delete_file",
                expect.anything(),
            );
        });
        const publishButtons = within(publishRow).getAllByRole("button");
        fireEvent.click(publishButtons[publishButtons.length - 1]);
        fireEvent.click(await screen.findByText(/删除|delete|com_knowledge\.delete/i));
        await waitFor(() => {
            expect(handleDeleteFile).toHaveBeenCalledWith("311");
        });
    });

    test("hides publish action without knowledge space publish permission", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.TEAM,
        });
        const file = makeFile("302", "无权限文件.pdf", {
            type: FileType.PDF,
            status: FileStatus.SUCCESS,
            spaceId: "team-1",
        });
        mockCheckPermission.mockImplementation((objectType, _objectId, _relation, permissionId) => {
            if (objectType === "knowledge_space" && permissionId === "publish_file") {
                return Promise.resolve({ allowed: false });
            }
            if (objectType === "knowledge_space" && permissionId === "upload_file_to_space") {
                return Promise.resolve({ allowed: true });
            }
            return Promise.resolve({ allowed: true });
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-302");

        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_space",
                "team-1",
                "can_edit",
                "publish_file",
                expect.any(Object),
            );
        });
        fireEvent.mouseEnter(fileRow);
        expect(within(fileRow).queryByRole("button", { name: "发布" })).not.toBeInTheDocument();
    });

    test("disables publish action for non-success file when space publish permission exists", async () => {
        const teamSpace = makeSpace("team-1", "团队空间01", {
            role: SpaceRole.MEMBER,
            spaceLevel: SpaceLevel.TEAM,
        });
        const successFile = makeFile("303", "可发布.pdf", {
            type: FileType.PDF,
            status: FileStatus.SUCCESS,
            spaceId: "team-1",
        });
        const processingFile = makeFile("304", "解析中文件.pdf", {
            type: FileType.PDF,
            status: FileStatus.PROCESSING,
            spaceId: "team-1",
        });
        mockCheckPermission.mockImplementation((objectType, _objectId, _relation, permissionId) => {
            if (objectType === "knowledge_space" && permissionId === "publish_file") {
                return Promise.resolve({ allowed: true });
            }
            return Promise.resolve({ allowed: true });
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [successFile, processingFile],
            total: 2,
        } as any);

        renderWorkbench();

        const successRow = await screen.findByTestId("file-tree-row-303");
        const processingRow = await screen.findByTestId("file-tree-row-304");

        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_space",
                "team-1",
                "can_edit",
                "publish_file",
                expect.any(Object),
            );
        });
        fireEvent.mouseEnter(successRow);
        fireEvent.mouseEnter(processingRow);
        expect(within(successRow).getByRole("button", { name: "发布" })).toBeEnabled();
        expect(within(processingRow).queryByRole("button", { name: "发布" })).not.toBeInTheDocument();

        expect(screen.queryByText("发布文件")).not.toBeInTheDocument();
    });

    test("opens approval center and notifications from portal shell messages", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);

        renderWorkbench();

        act(() => {
            window.dispatchEvent(new MessageEvent("message", {
                data: { type: "shougang-portal:open-approval-tasks" },
            }));
        });
        expect(await screen.findByTestId("approval-center-dialog")).toHaveTextContent("审批中心:my_tasks");

        act(() => {
            window.dispatchEvent(new MessageEvent("message", {
                data: { type: "shougang-portal:open-approval-requests" },
            }));
        });
        expect(await screen.findByTestId("approval-center-dialog")).toHaveTextContent("审批中心:my_requests");

        act(() => {
            window.dispatchEvent(new MessageEvent("message", {
                data: { type: "shougang-portal:open-notifications" },
            }));
        });
        expect(await screen.findByTestId("notifications-dialog")).toBeInTheDocument();
    });

    test("opens my uploads from portal shell user menu message", async () => {
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [], total: 0 } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();

        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(within(drawer).getByText("上传记录")).toBeInTheDocument();
        expect(listMyUploadedFilesApi).toHaveBeenCalledWith(expect.objectContaining({ page: 1, pageSize: 20 }));
    });

    test("uses Lanhu folder icons and keeps existing Bisheng file type icons in the portal file tree", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 7,
        });
        const markdownFile = makeFile("201", "后端开发.md");
        const pdfFile = makeFile("202", "架构开发文档.pdf", {
            type: FileType.PDF,
        });
        const docFile = makeFile("203", "数据库优化方案.doc", {
            type: FileType.DOC,
        });
        const xlsxFile = makeFile("204", "经营指标.xlsx", {
            type: "xlsx",
        });
        const unknownFile = makeFile("205", "未知格式文件.unknown", {
            type: "unknown",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, markdownFile, pdfFile, docFile, xlsxFile, unknownFile],
            total: 6,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        expect(within(folderRow).getByTestId("portal-folder-icon-101")).toHaveAttribute(
            "src",
            "/assets/knowledge-portal/folder-collapsed.png",
        );
        expect(within(folderRow).getByText("(1/7)")).toBeInTheDocument();
        expect(within(screen.getByTestId("file-tree-row-201")).getByTestId("legacy-file-icon-md")).toBeInTheDocument();
        expect(within(screen.getByTestId("file-tree-row-202")).getByTestId("legacy-file-icon-pdf")).toBeInTheDocument();
        expect(within(screen.getByTestId("file-tree-row-203")).getByTestId("legacy-file-icon-doc")).toBeInTheDocument();
        expect(within(screen.getByTestId("file-tree-row-204")).getByTestId("legacy-file-icon-xlsx")).toBeInTheDocument();
        expect(within(screen.getByTestId("file-tree-row-205")).getByTestId("legacy-file-icon-txt")).toBeInTheDocument();
    });

    test("lazy-loads child files when expanding a folder", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 7,
        });
        const childFile = makeFile("301", "前端开发.md", {
            parentId: "101",
            status: FileStatus.UPLOADING,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(({ parent_id }: any) => Promise.resolve(
            parent_id === "101"
                ? { data: [childFile], total: 1 }
                : { data: [folder], total: 1 },
        ) as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        fireEvent.click(within(folderRow).getByRole("button", { name: "展开技术文档" }));

        expect(within(folderRow).getByTestId("portal-folder-icon-101")).toHaveAttribute(
            "src",
            "/assets/knowledge-portal/folder-expanded.png",
        );
        const childRow = await screen.findByTestId("file-tree-row-301");
        expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
            space_id: "personal-1",
            parent_id: "101",
            page: 1,
            page_size: 20,
        }));
        expect(within(childRow).getByText("前端开发.md")).toBeInTheDocument();
        expect(within(childRow).getByText("上传中")).toBeInTheDocument();
    });

    test("checkbox selection does not preview while file row selection previews", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("checkbox"));

        expect(getFilePreviewApi).not.toHaveBeenCalled();
        expect(screen.queryByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).not.toBeInTheDocument();

        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        await waitFor(() => {
            expect(getFilePreviewApi).toHaveBeenCalledWith("personal-1", "201");
        });
    });

    test("posts portal location to parent frame when selecting a file", async () => {
        const originalParent = window.parent;
        const parentWindow = { postMessage: jest.fn() };
        Object.defineProperty(window, "parent", {
            configurable: true,
            value: parentWindow,
        });
        try {
            const personalSpace = makeSpace("personal-1", "我的技术文档", {
                role: SpaceRole.ADMIN,
            });
            const file = makeFile("201", "后端开发.md");
            jest.mocked(getGroupedSpacesApi).mockResolvedValue({
                publicSpaces: [],
                departmentSpaces: [],
                teamSpaces: [],
                personalSpaces: [personalSpace],
            } as any);
            jest.mocked(getSpaceChildrenApi).mockResolvedValue({
                data: [file],
                total: 1,
            } as any);

            renderWorkbench();

            const fileRow = await screen.findByTestId("file-tree-row-201");
            fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

            await waitFor(() => {
                expect(parentWindow.postMessage).toHaveBeenCalledWith(
                    expect.objectContaining({
                        type: "shougang-portal:knowledge-location",
                        spaceId: "personal-1",
                        fileId: "201",
                        fileName: "后端开发.md",
                    }),
                    "*",
                );
            });
        } finally {
            Object.defineProperty(window, "parent", {
                configurable: true,
                value: originalParent,
            });
        }
    });

    test("does not show an empty batch menu when selected entries have no batch actions", async () => {
        const teamSpace = makeSpace("team-1", "团队技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const firstFile = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
        });
        const secondFile = makeFile("202", "前端开发.md", {
            spaceId: "team-1",
        });
        mockCheckPermission.mockResolvedValue({ allowed: false });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(teamSpace as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [firstFile, secondFile],
            total: 2,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=team-1");

        const firstRow = await screen.findByTestId("file-tree-row-201");
        const secondRow = screen.getByTestId("file-tree-row-202");
        fireEvent.click(within(firstRow).getByRole("checkbox"));
        fireEvent.click(within(secondRow).getByRole("checkbox"));

        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalled();
        });
        expect(screen.queryByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).not.toBeInTheDocument();
    });

    test("hides the batch menu when download was the only permitted action", async () => {
        const teamSpace = makeSpace("team-1", "团队技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 0,
            fileNum: 1,
            spaceId: "team-1",
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
        });
        mockCheckPermission.mockImplementation((objectType, _objectId, relation, permissionId) => (
            Promise.resolve({
                allowed: relation === "can_read" &&
                    ((objectType === "folder" && permissionId === "download_folder") ||
                        (objectType === "knowledge_file" && permissionId === "download_file")),
            })
        ));
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(teamSpace as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=team-1");

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");
        expect(within(folderRow).getByText("0")).toBeInTheDocument();
        expect(within(folderRow).getByText("/1")).toBeInTheDocument();
        expect(within(fileRow).getByText(/成功|Success/)).toBeInTheDocument();
        fireEvent.click(within(folderRow).getByRole("checkbox"));
        fireEvent.click(within(fileRow).getByRole("checkbox"));

        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalled();
        });
        expect(screen.queryByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /批量下载|Batch download|com_knowledge\.batch_download|^download$/i })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /批量删除|Batch delete|com_knowledge\.batch_delete|^delete$/i })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /批量重试|Batch retry|com_knowledge\.batch_retry|^retry$/i })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: /批量添加标签|Batch add tags|com_knowledge\.batch_add_tags|^tag$/i })).not.toBeInTheDocument();
        expect(batchDownloadApi).not.toHaveBeenCalled();
    });

    test.each([
        ["file", false],
        ["folder", true],
    ] as const)("does not show batch download for an admin selecting one %s", async (_kind, folderOnly) => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const entry = makeFile("201", folderOnly ? "技术文档" : "后端开发.md", folderOnly ? {
            type: FileType.FOLDER,
            successFileNum: 0,
            fileNum: 1,
        } : {});
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [entry],
            total: 1,
        } as any);

        renderWorkbench();

        const row = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(row).getByRole("checkbox"));

        expect(await screen.findByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).toBeEnabled();
        expect(screen.queryByRole("button", { name: /批量下载|Batch download|com_knowledge\.batch_download|^download$/i })).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: /批量删除|Batch delete|com_knowledge\.batch_delete|^delete$/i })).toBeInTheDocument();
        expect(batchDownloadApi).not.toHaveBeenCalled();
    });

    test("keeps the row-level file download and hides the folder download", async () => {
        let resolveDownload!: () => void;
        jest.mocked(downloadWatermarkedKnowledgeFileApi).mockImplementation(() => new Promise<void>((resolve) => {
            resolveDownload = resolve;
        }));
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 1,
        });
        const file = makeFile("201", "后端开发.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");
        fireEvent.mouseEnter(folderRow);
        fireEvent.mouseEnter(fileRow);
        await waitFor(() => {
            expect(within(folderRow).queryByRole("button", { name: /下载|download|com_knowledge\.download/i })).not.toBeInTheDocument();
            expect(within(fileRow).getByRole("button", { name: /下载|download|com_knowledge\.download/i })).toBeInTheDocument();
        });

        const fileDownloadButton = within(fileRow).getByRole("button", { name: /下载|download|com_knowledge\.download/i });
        fireEvent.click(fileDownloadButton);
        fireEvent.click(fileDownloadButton);
        await waitFor(() => {
            expect(downloadWatermarkedKnowledgeFileApi).toHaveBeenCalledWith({
                spaceId: "personal-1",
                fileId: "201",
                entryPoint: "bisheng_knowledge_list",
                fallbackFileName: "后端开发.md",
            });
            expect(downloadWatermarkedKnowledgeFileApi).toHaveBeenCalledTimes(1);
            expect(fileDownloadButton).toBeDisabled();
        });
        await act(async () => resolveDownload());
        await waitFor(() => expect(fileDownloadButton).toBeEnabled());
        expect(batchDownloadApi).not.toHaveBeenCalled();
    });

    test("hides the folder download in portal card view", async () => {
        class MockResizeObserver {
            observe = jest.fn();
            unobserve = jest.fn();
            disconnect = jest.fn();
        }
        Object.defineProperty(window, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        Object.defineProperty(global, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        localStorage.setItem("knowledge-view-mode", "card");
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "检修资料", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 1,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder],
            total: 1,
        } as any);

        renderWorkbench();

        const folderName = await screen.findByText("检修资料");
        const folderCard = folderName.closest("[data-knowledge-file-item]");
        expect(folderCard).not.toBeNull();
        fireEvent.mouseEnter(folderCard!);
        await waitFor(() => {
            expect(within(folderCard as HTMLElement).queryByRole("button", {
                name: /下载|download|com_knowledge\.download/i,
            })).not.toBeInTheDocument();
        });
    });

    test("shows reparse action for failed and timeout files but not for violation files in portal row menu", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const failedFile = makeFile("201", "失败文档.md", {
            status: FileStatus.FAILED,
        });
        const successFile = makeFile("202", "成功文档.md", {
            status: FileStatus.SUCCESS,
        });
        const violationFile = makeFile("203", "违规文档.md", {
            status: FileStatus.VIOLATION,
        });
        const timeoutFile = makeFile("204", "超时文档.md", {
            status: FileStatus.TIMEOUT,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [failedFile, successFile, violationFile, timeoutFile],
            total: 4,
        } as any);

        renderWorkbench();

        const failedRow = await screen.findByTestId("file-tree-row-201");
        const successRow = screen.getByTestId("file-tree-row-202");
        const violationRow = screen.getByTestId("file-tree-row-203");
        const timeoutRow = screen.getByTestId("file-tree-row-204");
        fireEvent.mouseEnter(failedRow);
        fireEvent.mouseEnter(successRow);
        fireEvent.mouseEnter(violationRow);
        fireEvent.mouseEnter(timeoutRow);

        expect(within(failedRow).getByRole("button", { name: "重新解析" })).toBeInTheDocument();
        expect(within(violationRow).queryByRole("button", { name: "重新解析" })).not.toBeInTheDocument();
        expect(within(timeoutRow).getByRole("button", { name: "重新解析" })).toBeInTheDocument();
        expect(within(successRow).queryByRole("button", { name: "重新解析" })).not.toBeInTheDocument();

        fireEvent.click(within(failedRow).getByRole("button", { name: "重新解析" }));

        await waitFor(() => {
            expect(batchRetryApi).toHaveBeenCalledWith("personal-1", [201]);
        });
    });

    test("shows folder permission management action only when the folder is manageable", async () => {
        const teamSpace = makeSpace("team-1", "团队技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const manageableFolder = makeFile("101", "可管理目录", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 7,
        });
        const hiddenFolder = makeFile("102", "无权限目录", {
            type: FileType.FOLDER,
            successFileNum: 0,
            fileNum: 3,
        });
        mockCheckPermission.mockImplementation((objectType, objectId, relation, permissionId) => {
            if (objectType === "folder" && objectId === "101" && relation === "can_read" && permissionId === "download_folder") {
                return Promise.resolve({ allowed: true });
            }
            if (objectType === "folder" && objectId === "102" && relation === "can_read" && permissionId === "download_folder") {
                return Promise.resolve({ allowed: true });
            }
            return Promise.resolve({ allowed: false });
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [manageableFolder, hiddenFolder],
            total: 2,
        } as any);
        const { canOpenPermissionDialog } = jest.requireMock("~/api/permission");
        canOpenPermissionDialog.mockImplementation((resourceType: string, resourceId: string) => (
            Promise.resolve(resourceType === "folder" && resourceId === "101")
        ));

        renderWorkbench();

        const manageableRow = await screen.findByTestId("file-tree-row-101");
        const hiddenRow = screen.getByTestId("file-tree-row-102");

        await waitFor(() => {
            expect(within(manageableRow).getByRole("button", { name: "更多可管理目录操作" })).toBeInTheDocument();
        });
        expect(within(hiddenRow).queryByRole("button", { name: "更多无权限目录操作" })).not.toBeInTheDocument();

        fireEvent.click(within(manageableRow).getByRole("button", { name: "权限管理" }));

        expect(screen.getByTestId("space-share-dialog")).toHaveTextContent("成员管理:folder:可管理目录");
    });

    test("hides file and folder permission management actions for personal spaces", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
            spaceLevel: undefined,
            space_level: SpaceLevel.PERSONAL,
        });
        const folder = makeFile("101", "个人目录", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 2,
        });
        const file = makeFile("201", "个人文档.md");
        const { canOpenPermissionDialog } = jest.requireMock("~/api/permission");
        canOpenPermissionDialog.mockResolvedValue(true);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = await screen.findByTestId("file-tree-row-201");

        await act(async () => undefined);
        fireEvent.mouseEnter(folderRow);
        fireEvent.mouseEnter(fileRow);
        await waitFor(() => {
            expect(screen.getAllByRole("button", { name: /下载|download|com_knowledge\.download/i }).length).toBeGreaterThan(0);
        });

        expect(canOpenPermissionDialog).not.toHaveBeenCalled();
        expect(within(folderRow).queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();
        expect(within(fileRow).queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();
        expect(screen.queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();

        fireEvent.click(within(fileRow).getByRole("button", { name: "打开个人文档.md" }));
        const actions = await screen.findByTestId("portal-document-actions");
        expect(within(actions).queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();

        const rail = await screen.findByTestId("portal-tool-rail");
        expect(within(rail).queryByRole("button", { name: "权限" })).not.toBeInTheDocument();
    });

    test("hides card view file and folder permission management actions for personal spaces", async () => {
        class MockResizeObserver {
            observe = jest.fn();
            unobserve = jest.fn();
            disconnect = jest.fn();
        }
        Object.defineProperty(window, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        Object.defineProperty(global, "ResizeObserver", {
            configurable: true,
            writable: true,
            value: MockResizeObserver,
        });
        localStorage.setItem("knowledge-view-mode", "card");
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
            spaceLevel: undefined,
            space_level: SpaceLevel.PERSONAL,
        });
        const folder = makeFile("101", "个人目录", {
            type: FileType.FOLDER,
            successFileNum: 1,
            fileNum: 2,
        });
        const file = makeFile("201", "个人文档.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, file],
            total: 2,
        } as any);

        renderWorkbench();

        const folderName = await screen.findByText("个人目录");
        const fileName = await screen.findByText("个人文档.md");
        const folderCard = folderName.closest(".group");
        const fileCard = fileName.closest(".group");
        expect(folderCard).not.toBeNull();
        expect(fileCard).not.toBeNull();

        fireEvent.mouseEnter(folderCard!);
        fireEvent.mouseEnter(fileCard!);

        await waitFor(() => {
            expect(screen.getAllByRole("button", { name: /下载|download|com_knowledge\.download/i }).length).toBeGreaterThan(0);
        });

        expect(screen.queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();
    });

    test("renders document preview actions with the share action hidden", async () => {
        let resolveDownload!: () => void;
        jest.mocked(downloadWatermarkedKnowledgeFileApi).mockImplementation(() => new Promise<void>((resolve) => {
            resolveDownload = resolve;
        }));
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "RPT-PP-00000001",
            size: 2048,
            updatedAt: "2026-05-20T12:30:00",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(teamSpace as any);

        renderWorkbench("/knowledge-portal?spaceId=team-1");

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const actions = await screen.findByTestId("portal-document-actions");
        expect(
            within(actions).getAllByRole("button").map((button) => button.getAttribute("aria-label")),
        ).toEqual([
            "编辑标签",
            "下载",
            "权限管理",
        ]);
        expect(within(actions).queryByRole("button", { name: "AI 对话" })).not.toBeInTheDocument();

        fireEvent.click(within(actions).getByRole("button", { name: "编辑标签" }));
        expect(screen.getByTestId("edit-tags-modal")).toBeInTheDocument();

        expect(within(actions).queryByRole("button", { name: "分享" })).not.toBeInTheDocument();

        const downloadButton = within(actions).getByRole("button", { name: "下载" });
        fireEvent.click(downloadButton);
        fireEvent.click(downloadButton);
        await waitFor(() => {
            expect(downloadWatermarkedKnowledgeFileApi).toHaveBeenCalledWith({
                spaceId: "team-1",
                fileId: "201",
                entryPoint: "bisheng_preview",
                fallbackFileName: "后端开发.md",
            });
            expect(downloadWatermarkedKnowledgeFileApi).toHaveBeenCalledTimes(1);
            expect(downloadButton).toBeDisabled();
        });
        await act(async () => resolveDownload());
        await waitFor(() => expect(downloadButton).toBeEnabled());

        jest.mocked(downloadWatermarkedKnowledgeFileApi).mockRejectedValueOnce(new Error("水印 PDF 生成失败"));
        fireEvent.click(downloadButton);
        await waitFor(() => {
            expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({
                message: "水印 PDF 生成失败",
                severity: NotificationSeverity.ERROR,
            }));
            expect(downloadButton).toBeEnabled();
        });

        fireEvent.click(within(actions).getByRole("button", { name: "权限管理" }));
        expect(screen.getByTestId("space-share-dialog")).toHaveTextContent("成员管理:knowledge_file:后端开发.md");
    });

    test("updates tags in place after editing without refetching the file list", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "RPT-PP-00000001",
            size: 2048,
            tags: [{ id: 1, name: "技术文档" }],
            updatedAt: "2026-05-20T12:30:00",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const actions = await screen.findByTestId("portal-document-actions");
        fireEvent.click(within(actions).getByRole("button", { name: "编辑标签" }));

        const modal = await screen.findByTestId("edit-tags-modal");
        expect(within(modal).getByTestId("edit-tags-initial-ids")).toHaveTextContent("1");

        // The initial list load happened on mount; ignore it and watch for any refetch.
        jest.mocked(getSpaceChildrenApi).mockClear();

        fireEvent.click(within(modal).getByRole("button", { name: "保存标签" }));

        await waitFor(() => {
            expect(mockUpdateFileTagsApi).toHaveBeenCalledWith("team-1", "201", [3]);
        });

        // Editing a single file's tags must not reload the whole file list.
        expect(getSpaceChildrenApi).not.toHaveBeenCalled();

        // The file's tag state is patched in place: re-opening shows the new tag.
        fireEvent.click(within(actions).getByRole("button", { name: "编辑标签" }));
        const reopened = await screen.findByTestId("edit-tags-modal");
        expect(within(reopened).getByTestId("edit-tags-initial-ids")).toHaveTextContent("3");
    });

    test("opens document AI from the right rail as a drawer and hides left panes until closed", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "RPT-PP-00000001",
            size: 2048,
            updatedAt: "2026-05-20T12:30:00",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "AI 对话" }));

        const aiDrawer = await screen.findByTestId("portal-ai-drawer");
        expect(aiDrawer).toHaveTextContent("AI对话");
        expect(aiDrawer).not.toHaveTextContent("后端开发.md");
        expect(aiDrawer).not.toHaveTextContent("全部知识库/团队/科室知识库/我的技术文档/后端开发.md");
        expect(aiDrawer).not.toHaveTextContent("2.0 KB");
        expect(within(aiDrawer).getByTestId("ai-assistant-panel")).toHaveTextContent("文件AI:team-1:201");
        expect(within(aiDrawer).getByTestId("ai-assistant-panel")).toHaveTextContent("门户抽屉模式:true");
        expect(screen.queryByTestId("portal-info-drawer")).not.toBeInTheDocument();
        expect(screen.queryByTestId("active-space-title")).not.toBeInTheDocument();
        expect(screen.queryByTestId("space-group-team")).not.toBeInTheDocument();

        fireEvent.click(within(aiDrawer).getByRole("button", { name: "关闭AI抽屉" }));

        expect(screen.queryByTestId("portal-ai-drawer")).not.toBeInTheDocument();
        expect(await screen.findByTestId("portal-preview-page")).toHaveTextContent("后端开发.md");
        expect(screen.queryByTestId("active-space-title")).not.toBeInTheDocument();
        expect(screen.queryByTestId("portal-file-table")).not.toBeInTheDocument();
        expect(screen.getByTestId("space-group-team")).toBeInTheDocument();
    });

    test("keeps the document preview share entry commented out", () => {
        const previewSource = readFileSync(path.join(__dirname, "components/DocumentPreview.tsx"), "utf8");
        const previewWorkspaceSource = readFileSync(path.join(__dirname, "components/PortalPreviewWorkspace.tsx"), "utf8");

        expect(previewSource).toContain('title="分享"');
        expect(stripComments(previewSource)).not.toContain('title="分享"');
        expect(previewWorkspaceSource).toContain('onOpenShare={() => setActivePanel("share")}');
        expect(stripComments(previewWorkspaceSource)).not.toContain('onOpenShare={() => setActivePanel("share")}');
    });

    test("wires every BiSheng knowledge download entry to the watermarked PDF helper", () => {
        const workbenchSource = stripComments(readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.tsx"), "utf8"));
        const spaceDetailSource = stripComments(readFileSync(path.join(__dirname, "../SpaceDetail/index.tsx"), "utf8"));
        const filePreviewSource = stripComments(readFileSync(path.join(__dirname, "../FilePreview/FilePreviewPage.tsx"), "utf8"));

        expect(workbenchSource).toContain("downloadWatermarkedKnowledgeFileApi");
        expect(workbenchSource).toContain('"bisheng_favorite"');
        expect(workbenchSource).toContain('"bisheng_preview"');
        expect(workbenchSource).toContain("hideFolderDownload");
        expect(spaceDetailSource).toContain("downloadWatermarkedKnowledgeFileApi");
        expect(spaceDetailSource).toContain("hideFolderDownload = false");
        expect(spaceDetailSource).toContain('entryPoint: "bisheng_knowledge_list"');
        expect(spaceDetailSource).toContain('entryPoint: "bisheng_version_history"');
        expect(filePreviewSource).toContain("downloadWatermarkedKnowledgeFileApi");
        expect(filePreviewSource).toContain('entryPoint: "bisheng_preview"');
        expect(`${workbenchSource}\n${spaceDetailSource}\n${filePreviewSource}`).not.toContain("getFileDownloadApi");
    });

    test("patches search results when accepting or rejecting an alias", () => {
        const workbenchSource = stripComments(readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.tsx"), "utf8"));
        expect(workbenchSource).toContain("setFiles: setDisplayFiles");
        expect(workbenchSource).toContain("files: pageData");
        expect(workbenchSource).toContain("applyKnowledgeFileAliasDecision");
    });

    test("hides document preview permission action without file management permission", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "RPT-PP-00000001",
        });
        const { canOpenPermissionDialog } = jest.requireMock("~/api/permission");
        canOpenPermissionDialog.mockResolvedValue(false);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const actions = await screen.findByTestId("portal-document-actions");
        await waitFor(() => {
            expect(within(actions).queryByRole("button", { name: "权限管理" })).not.toBeInTheDocument();
        });
        expect(screen.queryByTestId("space-share-dialog")).not.toBeInTheDocument();
    });

    test("shows the portal right rail only after selecting a file with the required preview entries", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        await screen.findByTestId("active-space-title");
        expect(screen.queryByTestId("portal-tool-rail")).not.toBeInTheDocument();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const rail = await screen.findByTestId("portal-tool-rail");
        expect(within(rail).getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual([
            "侧边栏展开和关闭",
            "属性",
            "时间",
            "来源",
            "使用",
            "AI 对话",
        ]);
        expect(within(rail).queryByRole("button", { name: "摘要" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "分享" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "AI 助手" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "标签" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "下载" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "更多能力" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "智能入库" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "复杂版本管理" })).not.toBeInTheDocument();
        expect(within(rail).queryByRole("button", { name: "外部链接" })).not.toBeInTheDocument();
    });

    test("shows share identity and direct source location in the source drawer", async () => {
        const targetSpace = makeSpace("target-space", "被分享知识库", {
            spaceLevel: SpaceLevel.DEPARTMENT,
            role: SpaceRole.ADMIN,
            ownerName: "接收部门",
        });
        const sharedFile = makeFile("share-201", "共享制度.pdf", {
            spaceId: "target-space",
            entryType: "share",
            folderPath: "/receiver-folder",
            sourceSpaceId: "source-space",
            sourceSpaceName: "来源知识库",
            sourceDepartmentName: "来源部门",
            sourcePath: "来源知识库>源目录/共享制度.pdf",
            originalUploaderName: "最初上传人张三",
            originalKnowledgeName: "最初个人知识库",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [targetSpace],
            teamSpaces: [],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceInfoApi).mockResolvedValue(targetSpace as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [sharedFile],
            page_size: 20,
            has_more: false,
            next_cursor: null,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=target-space");

        const fileRow = await screen.findByTestId("file-tree-row-share-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开共享制度.pdf" }));
        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "来源" }));
        const drawer = await screen.findByTestId("portal-info-drawer");

        expect(drawer).toHaveTextContent("来源部门");
        expect(drawer).toHaveTextContent("文件来源");
        expect(drawer).toHaveTextContent("分享文件");
        expect(drawer).toHaveTextContent("来源知识库");
        expect(drawer).toHaveTextContent("来源知识库>源目录/共享制度.pdf");
        expect(drawer).not.toHaveTextContent("原始上传人");
        expect(drawer).not.toHaveTextContent("最初上传人张三");
        expect(drawer).toHaveTextContent("原始上传知识库");
        expect(drawer).toHaveTextContent("最初个人知识库");
        expect(getSpaceInfoApi).not.toHaveBeenCalledWith("source-space");
        expect(drawer).not.toHaveTextContent("接收部门");
        expect(drawer).not.toHaveTextContent("被分享知识库");
        expect(drawer).not.toHaveTextContent("/receiver-folder");
    });

    test("shows drawer tabs with screenshot-aligned detail fields", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            createdAt: "2025-12-16T16:11:12",
            fileEncoding: "202512160001",
            fileSource: "channel",
            tags: [{ id: 1, name: "数据库优化" }, { id: 2, name: "性能提升" }],
            size: 2.3 * 1024 * 1024,
            updatedAt: "2025-12-16T16:11:12",
            user_name: "陈亮",
            version_no: 1,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);
        jest.mocked(getFileStatsApi).mockResolvedValue({
            downloads: 652,
            views: 1216,
            favorites: 18,
        } as any);

        renderWorkbench("/knowledge-portal?spaceId=team-1");

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "侧边栏展开和关闭" }));
        const drawer = await screen.findByTestId("portal-info-drawer");
        expect(within(drawer).getByRole("tablist", { name: "文件详情" })).toBeInTheDocument();
        expect(within(drawer).getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
            "属性",
            "时间",
            "来源",
            "使用",
            "权限",
        ]);
        expect(within(drawer).getByRole("tab", { name: "属性" })).toHaveAttribute("aria-selected", "true");
        expect(within(drawer).getByText("文件名")).toBeInTheDocument();
        expect(within(drawer).getByText("后端开发")).toBeInTheDocument();
        expect(within(drawer).queryByText("后端开发.md")).not.toBeInTheDocument();
        expect(within(drawer).getByText("202512160001")).toBeInTheDocument();
        expect(within(drawer).getByText("此处为中文说明占位")).toBeInTheDocument();
        expect(within(drawer).getByText("文件类型")).toBeInTheDocument();
        expect(within(drawer).getByText("业务域类型")).toBeInTheDocument();
        expect(within(drawer).getAllByText("未识别").length).toBeGreaterThanOrEqual(1);
        expect(within(drawer).getByText("2.3 MB")).toBeInTheDocument();
        expect(within(drawer).getByText("md")).toBeInTheDocument();
        expect(within(drawer).getByText("数据库优化")).toBeInTheDocument();
        expect(within(drawer).getByText("性能提升")).toBeInTheDocument();
        expect(within(drawer).getByText("1.0")).toBeInTheDocument();

        fireEvent.click(within(rail).getByRole("button", { name: "侧边栏展开和关闭" }));
        expect(screen.queryByTestId("portal-info-drawer")).not.toBeInTheDocument();

        fireEvent.click(within(rail).getByRole("button", { name: "时间" }));
        expect(screen.getByRole("tab", { name: "时间" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("创建时间");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("2025-12-16 16:11:12");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("最后修改时间");
        expect(screen.getByTestId("portal-info-drawer")).not.toHaveTextContent("解析状态");

        fireEvent.click(screen.getByRole("tab", { name: "来源" }));
        expect(screen.getByRole("tab", { name: "来源" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("上传人");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("更新人");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("陈亮");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("部门");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("产品研发中心-数智组");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("知识库");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("路径");
        expect(screen.getByTestId("portal-info-drawer")).not.toHaveTextContent("原始上传人");
        expect(screen.getByTestId("portal-info-drawer")).not.toHaveTextContent("原始上传知识库");

        fireEvent.click(within(rail).getByRole("button", { name: "使用" }));
        expect(screen.getByRole("tab", { name: "使用" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("下载次数");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("浏览次数");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("收藏次数");
        await waitFor(() => {
            expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("652");
            expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("1216");
            expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("18");
        });

        fireEvent.click(within(rail).getByRole("button", { name: "权限" }));
        expect(screen.getByRole("tab", { name: "权限" })).toHaveAttribute("aria-selected", "true");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("当前角色");
        expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("管理员");
        expect(screen.queryByTestId("space-share-dialog")).not.toBeInTheDocument();
    });

    test("edits the selected file classification from the portal property drawer when file edit permission exists", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "SGGF-STD-EM-20260600000001",
        });
        mockCheckPermission.mockResolvedValue({ allowed: true });
        jest.mocked(updateFileEncoding)
            .mockResolvedValueOnce({ ...file, fileEncoding: "SGGF-RPT-EM-20260600000001" } as any)
            .mockResolvedValueOnce({ ...file, fileEncoding: "SGGF-RPT-PP-20260600000001" } as any);
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "侧边栏展开和关闭" }));
        const drawer = await screen.findByTestId("portal-info-drawer");

        expect(within(drawer).queryByRole("button", { name: "编辑文件编码" })).not.toBeInTheDocument();
        expect(screen.queryByDisplayValue("SGGF-STD-EM-20260600000001")).not.toBeInTheDocument();
        expect(getPortalCategoryButton(drawer, "修改后端开发.md文件类型", "标准规范 / --")).toBeInTheDocument();
        expect(within(drawer).getByLabelText("修改后端开发.md业务域类型 当前业务域：EM")).toHaveDisplayValue("EM / 能源");

        selectPortalSubcategory(drawer, "修改后端开发.md文件类型", "标准规范 / --", "报告", "报告 / 报告");

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("team-1", "201", "SGGF-RPT-EM-20260600000001", "RPT");
        });

        fireEvent.change(within(drawer).getByLabelText("修改后端开发.md业务域类型 当前业务域：EM"), {
            target: { value: "PP" },
        });

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("team-1", "201", "SGGF-RPT-PP-20260600000001");
        });
        await waitFor(() => {
            expect(screen.getByTestId("portal-info-drawer")).toHaveTextContent("SGGF-RPT-PP-20260600000001");
        });
        expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({
            message: "编码更新成功",
        }));
    });

    test("keeps the portal property drawer file encoding read-only without file edit permission", async () => {
        const teamSpace = makeSpace("team-1", "我的技术文档", {
            spaceLevel: SpaceLevel.TEAM,
            role: SpaceRole.MEMBER,
        });
        const file = makeFile("201", "后端开发.md", {
            spaceId: "team-1",
            fileEncoding: "RPT-PP-00000001",
        });
        mockCheckPermission.mockImplementation((_objectType, _objectId, _relation, permissionId) => (
            Promise.resolve({ allowed: permissionId !== "rename_file" })
        ));
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [teamSpace],
            personalSpaces: [],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        const rail = await screen.findByTestId("portal-tool-rail");
        fireEvent.click(within(rail).getByRole("button", { name: "侧边栏展开和关闭" }));
        const drawer = await screen.findByTestId("portal-info-drawer");

        await waitFor(() => {
            expect(mockCheckPermission).toHaveBeenCalledWith(
                "knowledge_file",
                "201",
                "can_edit",
                "rename_file",
                expect.any(Object),
            );
        });
        const actions = await screen.findByTestId("portal-document-actions");
        expect(within(actions).queryByRole("button", { name: "编辑标签" })).not.toBeInTheDocument();
        expect(within(drawer).getByText("RPT-PP-00000001")).toBeInTheDocument();
        expect(within(drawer).queryByRole("button", { name: "编辑文件编码" })).not.toBeInTheDocument();
        expect(updateFileEncoding).not.toHaveBeenCalled();
    });

    test("expands summary content in a stacked original summary bar and toggles button state", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const file = makeFile("201", "后端开发.md", {
            summary: "这是一段完整的文档摘要内容",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [file],
            total: 1,
        } as any);

        renderWorkbench();

        const fileRow = await screen.findByTestId("file-tree-row-201");
        fireEvent.click(within(fileRow).getByRole("button", { name: "打开后端开发.md" }));

        expect(screen.queryByText("保存摘要")).not.toBeInTheDocument();

        const summaryToggle = await screen.findByRole("button", { name: "查看文档摘要" });
        const summaryBar = screen.getByTestId("portal-summary-bar");
        fireEvent.click(summaryToggle);

        expect(summaryToggle).toHaveAttribute("aria-expanded", "true");
        expect(summaryToggle).toHaveAccessibleName("收起文档摘要");
        const summaryHeader = within(summaryBar).getByTestId("portal-summary-header");
        const summaryContent = within(summaryBar).getByTestId("portal-summary-content");
        expect(summaryHeader).toHaveTextContent("文档摘要");
        expect(summaryContent).toHaveTextContent("这是一段完整的文档摘要内容");
        expect(Array.from(summaryBar.children)).toEqual([summaryHeader, summaryContent]);
        expect(screen.queryByTestId("portal-summary-detail")).not.toBeInTheDocument();

        fireEvent.click(summaryToggle);

        expect(summaryToggle).toHaveAttribute("aria-expanded", "false");
        expect(summaryToggle).toHaveAccessibleName("查看文档摘要");
        expect(screen.queryByText("摘要内容")).not.toBeInTheDocument();
    });

    test("styles expanded summary as a stacked pale blue block without height limit", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const expandedRule = css.match(/\.summaryBarExpanded\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const expandedHeaderRule = css.match(/\.summaryBarExpanded\s+\.summaryHeader\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const expandedTextRule = css.match(/\.summaryBarExpanded\s+\.summaryText\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const summaryTextRule = css.match(/\.summaryText\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(expandedRule).toMatch(/flex-direction\s*:\s*column/);
        expect(expandedRule).toMatch(/background\s*:\s*#eef4ff/);
        expect(expandedHeaderRule).not.toMatch(/display\s*:\s*contents/);
        expect(expandedTextRule).toMatch(/margin-left\s*:\s*calc\(var\(--summary-icon-size\)\s*\+\s*var\(--summary-title-gap\)\)/);
        expect(expandedTextRule).toMatch(/white-space\s*:\s*pre-wrap/);
        expect(expandedTextRule).toMatch(/cursor\s*:\s*text/);
        expect(summaryTextRule).toMatch(/user-select\s*:\s*text/);
        expect(expandedTextRule).not.toMatch(/padding-left\s*:/);
        expect(expandedTextRule).not.toMatch(/grid-column\s*:/);
        expect(expandedTextRule).not.toMatch(/max-height\s*:/);
    });

    test("keeps the active file row from changing tree indentation", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const activeRule = css.match(/\.treeRowActive\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(activeRule).not.toMatch(/margin-left\s*:/);
        expect(activeRule).not.toMatch(/width\s*:\s*calc\(100%\s*-/);
    });

    test("scrolls the whole document preview instead of only the article area", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const documentShellRule = css.match(/\.documentShell\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const previewHostRule = css.match(/\.previewHost\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(documentShellRule).toMatch(/overflow-y\s*:\s*auto/);
        expect(previewHostRule).not.toMatch(/overflow\s*:\s*auto/);
        expect(previewHostRule).not.toMatch(/overflow-y\s*:\s*auto/);
    });

    test("sizes the knowledge space sidebar and file pane to the reference layout ratio", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const sidebarShellRule = css.match(/\.spaceSidebarShell\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const filePaneRule = css.match(/\.filePane\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const collapsedRule = css.match(/\.spaceSidebarShell\.spaceSidebarShellCollapsed\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(sidebarShellRule).toMatch(/width\s*:\s*280px/);
        expect(sidebarShellRule).toMatch(/min-width\s*:\s*280px/);
        expect(filePaneRule).toMatch(/width\s*:\s*360px/);
        expect(filePaneRule).toMatch(/min-width\s*:\s*360px/);
        expect(collapsedRule).toMatch(/width\s*:\s*72px/);
    });

    test("keeps the knowledge sidebar content compact and aligned left", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const spaceHeaderRule = css.match(/\.spaceHeader\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const spaceHeaderIconRule = css.match(/\.spaceHeaderIcon\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const groupRowRule = css.match(/\.groupRow\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const groupIconRule = css.match(/\.groupIcon\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const groupLabelRule = css.match(/\.groupToggleButton strong\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const spaceSelectRule = css.match(/\.spaceSelectButton\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const createSpaceRule = css.match(/\.createSpaceRow\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const spaceNameRule = css.match(/\.spaceName\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(spaceHeaderRule).toMatch(/height\s*:\s*56px/);
        expect(spaceHeaderRule).toMatch(/padding\s*:\s*0 16px/);
        expect(spaceHeaderRule).toMatch(/font-size\s*:\s*18px/);
        expect(spaceHeaderIconRule).toMatch(/width\s*:\s*18px/);
        expect(spaceHeaderIconRule).toMatch(/height\s*:\s*18px/);
        expect(groupRowRule).toMatch(/padding\s*:\s*0 16px 0 24px/);
        expect(groupIconRule).toMatch(/width\s*:\s*16px/);
        expect(groupIconRule).toMatch(/height\s*:\s*16px/);
        expect(groupLabelRule).toMatch(/font-size\s*:\s*15px/);
        expect(spaceSelectRule).toMatch(/padding\s*:\s*0 0 0 52px/);
        expect(createSpaceRule).toMatch(/padding\s*:\s*0 16px 0 52px/);
        expect(spaceNameRule).toMatch(/font-size\s*:\s*15px/);
    });

    test("keeps upload review table inside a wide dialog instead of overflowing the modal", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const reviewContentRule = css.match(/\.uploadReviewContent\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const reviewInnerRule = css.match(/\.uploadReviewInner\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const reviewTableRule = css.match(/\.uploadReviewTable\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(reviewContentRule).toMatch(/max-width\s*:\s*min\(1280px,\s*calc\(100vw - 96px\)\)\s*!important/);
        expect(reviewContentRule).toMatch(/overflow\s*:\s*hidden/);
        expect(reviewInnerRule).toMatch(/max-width\s*:\s*100%/);
        expect(reviewInnerRule).toMatch(/overflow\s*:\s*hidden/);
        expect(reviewTableRule).toMatch(/width\s*:\s*100%/);
        expect(reviewTableRule).toMatch(/overflow\s*:\s*auto/);
    });

    test("keeps upload metadata controls responsive instead of overlapping adjacent fields", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const uploadContentRule = css.match(/\.uploadDialogContent\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const metadataGridRule = css.match(/\.uploadMetadataGrid\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const uploadFieldRule = css.match(/\.uploadField\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const uploadSelectRule = css.match(/\.uploadSelect\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const categoryDropdownRule = css.match(/\.uploadCategoryDropdown\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const categoryTriggerRule = css.match(/\.uploadCategoryTrigger\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(uploadContentRule).toMatch(/width\s*:\s*min\(920px,\s*calc\(100vw - 64px\)\)\s*!important/);
        expect(uploadContentRule).toMatch(/max-width\s*:\s*min\(920px,\s*calc\(100vw - 64px\)\)\s*!important/);
        expect(metadataGridRule).toMatch(/grid-template-columns\s*:\s*repeat\(auto-fit,\s*minmax\(min\(100%,\s*300px\),\s*1fr\)\)/);
        expect(uploadFieldRule).toMatch(/min-width\s*:\s*0/);
        expect(uploadSelectRule).toMatch(/width\s*:\s*100%/);
        expect(uploadSelectRule).toMatch(/min-width\s*:\s*0/);
        expect(categoryDropdownRule).toMatch(/min-width\s*:\s*0/);
        expect(categoryTriggerRule).toMatch(/min-width\s*:\s*0/);
        expect(categoryTriggerRule).toMatch(/max-width\s*:\s*100%/);
    });

    test("uses a right-side AI drawer sized to the reference layout", () => {
        const css = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.module.css"), "utf8");
        const aiDrawerRule = css.match(/\.aiDrawer\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const aiDrawerHeaderRule = css.match(/\.aiDrawerHeader\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";
        const aiDrawerBodyRule = css.match(/\.aiDrawerBody\s*\{(?<body>[^}]*)\}/)?.groups?.body ?? "";

        expect(aiDrawerRule).toMatch(/width\s*:\s*560px/);
        expect(aiDrawerRule).toMatch(/box-shadow\s*:\s*-6px 0 10px rgba\(0,\s*0,\s*0,\s*0\.1\)/);
        expect(aiDrawerRule).toMatch(/border-left\s*:\s*1px solid #dfe7f2/);
        expect(aiDrawerHeaderRule).toMatch(/height\s*:\s*46px/);
        expect(aiDrawerHeaderRule).toMatch(/padding\s*:\s*12px 16px 0/);
        expect(aiDrawerHeaderRule).toMatch(/border-bottom\s*:\s*1px solid #edf1f7/);
        expect(aiDrawerBodyRule).toMatch(/display\s*:\s*flex/);
        expect(css).toContain("portalAiPanel");
        expect(css).toContain("portalAiInput");
    });

    test("keeps the portal workbench entrypoint below the maintenance size limit", () => {
        const source = readFileSync(path.join(__dirname, "PortalKnowledgeWorkbench.tsx"), "utf8");
        const nonEmptyLineCount = source
            .split("\n")
            .filter((line) => line.trim().length > 0).length;

        expect(nonEmptyLineCount).toBeLessThanOrEqual(1400);
    });

    test("renders Lanhu file action buttons in the required order", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);

        renderWorkbench();

        await screen.findByTestId("active-space-title");

        const actions = screen.getByTestId("portal-file-actions");
        expect(
            within(actions).getAllByRole("button").map((button) => button.getAttribute("aria-label")).filter(Boolean),
        ).toEqual([
            "上传",
            "网页链接",
            "在线创建文档",
            "新建文件夹",
            "筛选",
        ]);
    });

    test("opens upload dialog from portal upload action and shows selected files with optional file category", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));

        const dialog = await screen.findByTestId("portal-upload-dialog");
        expect(within(dialog).getByText("上传文件")).toBeInTheDocument();
        const categoryTrigger = within(dialog).getByRole("button", { name: "文件分类 当前选择：AI 自动生成" });
        expect(categoryTrigger).toHaveTextContent("AI 自动生成");
        expect(within(dialog).queryByRole("tree", { name: "文件分类" })).not.toBeInTheDocument();
        fireEvent.click(categoryTrigger);
        const categoryTree = within(dialog).getByRole("tree", { name: "文件分类" });
        const reportCategoryButton = within(categoryTree).getByRole("button", { name: "报告" });
        expect(reportCategoryButton).toHaveAttribute("aria-expanded", "false");
        fireEvent.click(reportCategoryButton);
        expect(reportCategoryButton).toHaveAttribute("aria-expanded", "true");
        fireEvent.click(within(categoryTree).getByRole("button", { name: "报告 / 报告" }));
        expect(within(dialog).queryByRole("tree", { name: "文件分类" })).not.toBeInTheDocument();
        expect(within(dialog).getByRole("button", { name: "文件分类 当前选择：报告 / 报告" })).toBeInTheDocument();
        fireEvent.click(within(dialog).getByRole("button", { name: "清空文件分类选择" }));
        expect(within(dialog).getByRole("button", { name: "文件分类 当前选择：AI 自动生成" })).toBeInTheDocument();
        expect(within(dialog).queryByText("*")).not.toBeInTheDocument();
        expect(within(dialog).getByLabelText("业务域")).toHaveDisplayValue("AI 自动生成");
        expect(within(dialog).getByRole("option", { name: "PP / 生产" })).toHaveValue("PP");
        expect(within(dialog).getByText("文件标签")).toBeInTheDocument();
        expect(within(dialog).getByLabelText("目标知识库")).toHaveValue("设备部");
        expect(within(dialog).getByTestId("selected-upload-folder")).toHaveTextContent("未选择目录（AI推荐）");
        expect(within(dialog).getByRole("button", { name: "选择上传目录根目录" })).toBeInTheDocument();
        expect(mockHandleUploadFile).not.toHaveBeenCalled();

        const file = new File(["pdf"], "测试文档.pdf", { type: "application/pdf" });
        fireEvent.change(within(dialog).getByLabelText("选择文件"), {
            target: { files: [file] },
        });

        expect(within(dialog).getByText("已选择的文件 (1)")).toBeInTheDocument();
        expect(within(dialog).getByText("测试文档.pdf")).toBeInTheDocument();
        expect(within(dialog).getByRole("button", { name: "移除测试文档.pdf" })).toBeInTheDocument();
        const selectedFilesLabel = within(dialog).getByText("已选择的文件 (1)");
        const fileCategoryLabel = within(dialog).getByText("文件分类");
        expect(selectedFilesLabel.compareDocumentPosition(fileCategoryLabel) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    test("shows duplicate choices returned by a file dragged onto the portal list", async () => {
        mockUseFileUpload.mockReturnValue(createMockFileUpload({
            duplicateFiles: [{
                fileId: "duplicate-1",
                fileName: "重复文件.pdf",
                oldFileLevelPath: "/制度库",
                rawObj: { id: "duplicate-1" },
            }],
        }));

        renderWorkbench();

        expect(mockUseFileUpload).toHaveBeenCalled();
        expect(mockUseFileUpload.mock.results.at(-1)?.value.duplicateFiles).toHaveLength(1);
        expect(await screen.findByText("发现重复文件")).toBeInTheDocument();
        expect(screen.getByText("重复文件.pdf（/制度库）")).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "覆盖" }));
        expect(mockHandleDirectDuplicateOverwrite).toHaveBeenCalledTimes(1);
        expect(mockHandleDirectDuplicateSkip).not.toHaveBeenCalled();
    });

    test("passes files dropped on the portal list to the direct uploader", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);

        renderWorkbench();

        const file = new File(["pdf"], "重复文件.pdf", { type: "application/pdf" });
        fireEvent.drop(await screen.findByRole("button", { name: "上传" }), {
            dataTransfer: { files: [file], items: [] },
        });

        expect(mockHandleUploadFile).toHaveBeenCalledWith([file]);
    });

    test("loads existing and bound library tags in portal upload dialog", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(getSpaceTagsApi).mockResolvedValue([
            { id: 1, name: "已有标签", business_type: "tag_library" },
            { id: 2, name: "制度", business_type: "tag_library" },
            { id: 3, name: "技术文档", business_type: "tag_library" },
        ] as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");

        expect(await within(dialog).findByLabelText("选择标签已有标签")).toBeInTheDocument();
        expect(within(dialog).getByLabelText("选择标签制度")).toBeInTheDocument();
        expect(within(dialog).getByLabelText("选择标签技术文档")).toBeInTheDocument();
    });

    test("opens upload records after successful upload and supports moving uploaded file folder", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const registeredFile = makeFile("501", "测试文档.pdf", {
            type: FileType.PDF,
            status: FileStatus.PROCESSING,
        });
        const uploadedRecord = {
            ...registeredFile,
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "SGGF-STD-EM-20260600000001",
            fileSubcategoryCode: "STD",
            tags: [{ id: 1, name: "能源" }],
            summary: "AI 摘要",
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(uploadFileToServerApi).mockResolvedValue({ file_path: "/tmp/测试文档.pdf" } as any);
        jest.mocked(addFilesApi).mockResolvedValue([registeredFile] as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);
        jest.mocked(listKnowledgeFolders).mockImplementation(({ parent_id }: any = {}) => Promise.resolve({
            items: parent_id === 37
                ? [{ id: 38, file_name: "能源管理", file_type: 0 }]
                : [{ id: 37, file_name: "技术文档", file_type: 0 }],
            total: 1,
        } as any));
        jest.mocked(moveUploadedFileFolderApi).mockResolvedValue({
            ...registeredFile,
            parentId: "38",
            path: "/37/38",
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");
        const file = new File(["pdf"], "测试文档.pdf", { type: "application/pdf" });
        fireEvent.change(within(dialog).getByLabelText("选择文件"), {
            target: { files: [file] },
        });
        selectPortalSubcategory(dialog, "文件分类", "请选择", "标准规范", "标准规范 / 标准规范");
        fireEvent.change(within(dialog).getByLabelText("业务域"), {
            target: { value: "EM" },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: "上传" }));

        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(listMyUploadedFilesApi).toHaveBeenCalledWith(expect.objectContaining({ page: 1, pageSize: 20 }));
        expect(within(drawer).getByText("文件分类")).toBeInTheDocument();
        expect(within(drawer).getByText("业务域类型")).toBeInTheDocument();
        expect(within(drawer).getByText("文件编码")).toBeInTheDocument();
        expect(within(drawer).getByText("标签")).toBeInTheDocument();
        const uploadRecordHeaders = Array.from(drawer.querySelectorAll(".uploadRecordsHead span"))
            .map((header) => header.textContent?.trim() || "");
        expect(uploadRecordHeaders.indexOf("文件分类")).toBeLessThan(uploadRecordHeaders.indexOf("标签"));
        expect(uploadRecordHeaders.indexOf("业务域类型")).toBeLessThan(uploadRecordHeaders.indexOf("标签"));
        expect(within(drawer).queryByText("AI推荐文件类型")).not.toBeInTheDocument();
        expect(within(drawer).queryByText("AI标签")).not.toBeInTheDocument();
        expect(within(drawer).getByText("测试文档.pdf")).toBeInTheDocument();
        expect(within(drawer).getByText("个人知识库:设备部")).toBeInTheDocument();
        expect(within(drawer).getByText("解析中")).toHaveClass("uploadRecordStatusInfo");
        expect(within(drawer).getByText("根目录")).toBeInTheDocument();
        expect(within(drawer).getByText("SGGF-STD-EM-20260600000001")).toBeInTheDocument();
        expect(getPortalCategoryButton(drawer, "修改测试文档.pdf文件分类", "标准规范 / 标准规范")).toBeInTheDocument();
        expect(within(drawer).getByLabelText("修改测试文档.pdf业务域类型 当前业务域：EM")).toHaveDisplayValue("EM / 能源");
        expect(within(drawer).getAllByText("能源").length).toBeGreaterThanOrEqual(1);
        expect(within(drawer).queryByText("个人知识库 / 设备部")).not.toBeInTheDocument();
        expect(within(drawer).queryByText("AI业务域")).not.toBeInTheDocument();
        expect(within(drawer).queryByText("操作")).not.toBeInTheDocument();

        fireEvent.click(within(drawer).getByRole("button", { name: "修改测试文档.pdf上传目录 当前目录：根目录" }));
        const picker = await within(drawer).findByTestId("upload-record-folder-picker");
        expect(within(picker).getByText("选择上传目录")).toBeInTheDocument();
        expect(within(picker).getByRole("button", { name: "选择测试文档.pdf目标目录根目录" })).toBeInTheDocument();
        fireEvent.click(within(picker).getByRole("button", { name: "展开测试文档.pdf目标目录技术文档" }));
        fireEvent.click(await within(picker).findByRole("button", { name: "选择测试文档.pdf目标目录能源管理" }));
        fireEvent.click(within(drawer).getByRole("button", { name: "保存测试文档.pdf目录" }));

        await waitFor(() => {
            expect(moveUploadedFileFolderApi).toHaveBeenCalledWith("personal-1", "501", "38");
        });
    });

    test("groups pending upload records by knowledge space and shows compact queue positions", async () => {
        const uploadedRecords = [
            {
                ...makeFile("501", "等待文档.pdf", { type: FileType.PDF, status: FileStatus.WAITING }),
                spaceId: "10",
                spaceName: "设备知识库",
                folderPathName: "根目录",
                tags: [],
            },
            {
                ...makeFile("502", "解析文档.pdf", { type: FileType.PDF, status: FileStatus.PROCESSING }),
                spaceId: "10",
                spaceName: "设备知识库",
                folderPathName: "根目录",
                tags: [],
            },
            {
                ...makeFile("601", "重试文档.pdf", { type: FileType.PDF, status: FileStatus.REBUILDING }),
                spaceId: "20",
                spaceName: "安全知识库",
                folderPathName: "根目录",
                tags: [],
            },
        ];
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: uploadedRecords, total: 3 } as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockImplementation(async (knowledgeId) => {
            if (knowledgeId === 10) {
                return {
                    items: [
                        { fileId: 501, state: "queued", aheadWaitingCount: 7 },
                        { fileId: 502, state: "processing", aheadWaitingCount: null },
                    ],
                    activeCount: 2,
                    waitingCount: 8,
                    approximate: true,
                    asOf: "2026-08-06T10:00:00Z",
                };
            }
            return {
                items: [
                    { fileId: 601, state: "queued", aheadWaitingCount: 1 },
                ],
                activeCount: 2,
                waitingCount: 2,
                approximate: true,
                asOf: "2026-08-06T10:00:00Z",
            };
        });

        renderWorkbench();
        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");

        await waitFor(() => {
            expect(getKnowledgeParseQueuePositionsApi).toHaveBeenCalledWith(10, [501, 502]);
            expect(getKnowledgeParseQueuePositionsApi).toHaveBeenCalledWith(20, [601]);
        });
        expect(await within(drawer).findByText("排队中，前方约 7 个等待任务")).toBeInTheDocument();
        expect(within(drawer).getByText("排队中，前方约 1 个等待任务")).toBeInTheDocument();
        expect(within(drawer).getByText("解析中")).toBeInTheDocument();
        expect(within(drawer).queryByText(/标题提取|正式解析|重试解析|当前运行/)).not.toBeInTheDocument();
    });

    test("keeps upload rows visible and merges refreshed fields in place", async () => {
        const uploadedRecord = {
            ...makeFile("501", "刷新前文档.pdf", { type: FileType.PDF, status: FileStatus.SUCCESS }),
            spaceId: "10",
            spaceName: "设备知识库",
            folderPathName: "根目录",
            tags: [],
        };
        let resolveRefresh: ((value: any) => void) | undefined;
        const refreshResponse = new Promise((resolve) => {
            resolveRefresh = resolve;
        });
        jest.mocked(listMyUploadedFilesApi)
            .mockResolvedValueOnce({ data: [uploadedRecord], total: 1 } as any)
            .mockImplementationOnce(() => refreshResponse as any)
            .mockResolvedValue({
                data: [{ ...uploadedRecord, name: "刷新后文档.pdf", status: FileStatus.FAILED }],
                total: 1,
            } as any);

        renderWorkbench();
        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(await within(drawer).findByText("刷新前文档.pdf")).toBeInTheDocument();

        fireEvent.click(within(drawer).getByRole("button", { name: "刷新" }));

        expect(within(drawer).getByText("刷新前文档.pdf")).toBeInTheDocument();
        expect(within(drawer).queryByText("正在加载上传记录...")).not.toBeInTheDocument();

        await act(async () => {
            resolveRefresh?.({
                data: [{ ...uploadedRecord, name: "刷新后文档.pdf", status: FileStatus.FAILED }],
                total: 1,
            });
            await refreshResponse;
        });

        expect(await within(drawer).findByText("刷新后文档.pdf")).toBeInTheDocument();
        expect(within(drawer).getByText("解析失败")).toBeInTheDocument();
        expect(within(drawer).queryByText("刷新前文档.pdf")).not.toBeInTheDocument();
    });

    test("keeps the original upload status when queue positions are unavailable", async () => {
        const uploadedRecord = {
            ...makeFile("501", "等待文档.pdf", { type: FileType.PDF, status: FileStatus.WAITING }),
            spaceId: "10",
            spaceName: "设备知识库",
            folderPathName: "根目录",
            tags: [],
        };
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);
        jest.mocked(getKnowledgeParseQueuePositionsApi).mockRejectedValue(new Error("queue unavailable"));

        renderWorkbench();
        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");

        await waitFor(() => {
            expect(getKnowledgeParseQueuePositionsApi).toHaveBeenCalledWith(10, [501]);
        });
        expect(within(drawer).getByText("等待解析")).toBeInTheDocument();
        expect(within(drawer).queryByText(/前方约/)).not.toBeInTheDocument();
        expect(mockShowToast).not.toHaveBeenCalledWith(expect.objectContaining({ message: "queue unavailable" }));
    });

    test("does not query queue positions for terminal upload records", async () => {
        const uploadedRecord = {
            ...makeFile("501", "完成文档.pdf", { type: FileType.PDF, status: FileStatus.SUCCESS }),
            spaceId: "10",
            spaceName: "设备知识库",
            folderPathName: "根目录",
            tags: [],
        };
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);

        renderWorkbench();
        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");

        expect(await within(drawer).findByText("解析完成")).toBeInTheDocument();
        expect(getKnowledgeParseQueuePositionsApi).not.toHaveBeenCalled();
    });

    test("keeps the uploaded file current folder selected when editing upload records", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "嵌套目录文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.SUCCESS,
                parentId: "38",
                path: "/37/38",
            }),
            spaceName: "设备部",
            folderPathName: "技术文档/能源管理",
            fileEncoding: "SGGF-STD-EM-20260600000001",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);
        jest.mocked(listKnowledgeFolders).mockResolvedValue({
            items: [{ id: 37, file_name: "技术文档", file_type: 0 }],
            total: 1,
        } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        fireEvent.click(within(drawer).getByRole("button", { name: "修改嵌套目录文档.pdf上传目录 当前目录：技术文档/能源管理" }));

        const picker = await within(drawer).findByTestId("upload-record-folder-picker");
        expect(within(picker).getByText("已选择：技术文档/能源管理")).toBeInTheDocument();
    });

    test("edits uploaded record encoding by selecting file type and business domain", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "编码文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.SUCCESS,
            }),
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "SGGF-STD-EM-20260600000001",
            tags: [],
        };
        const nextEncoding = "SGGF-RPT-PP-20260600000001";
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValueOnce({ data: [uploadedRecord], total: 1 } as any)
            .mockResolvedValueOnce({ data: [{ ...uploadedRecord, fileEncoding: "SGGF-RPT-EM-20260600000001" }], total: 1 } as any)
            .mockResolvedValue({ data: [{ ...uploadedRecord, fileEncoding: nextEncoding }], total: 1 } as any);
        jest.mocked(updateFileEncoding).mockResolvedValue({
            ...uploadedRecord,
            fileEncoding: nextEncoding,
        } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(within(drawer).queryByRole("button", {
            name: "修改编码文档.pdf文件编码 当前编码：SGGF-STD-EM-20260600000001",
        })).not.toBeInTheDocument();
        expect(screen.queryByDisplayValue("SGGF-STD-EM-20260600000001")).not.toBeInTheDocument();

        const categoryButton = getPortalCategoryButton(drawer, "修改编码文档.pdf文件分类", "标准规范 / --");
        fireEvent.click(categoryButton);
        expect(within(drawer).getByRole("tree", { name: "修改编码文档.pdf文件分类" })).toBeInTheDocument();
        fireEvent.pointerDown(document.body);
        expect(within(drawer).queryByRole("tree", { name: "修改编码文档.pdf文件分类" })).not.toBeInTheDocument();

        selectPortalSubcategory(drawer, "修改编码文档.pdf文件分类", "标准规范 / --", "报告", "报告 / 报告");

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("personal-1", "501", "SGGF-RPT-EM-20260600000001", "RPT");
        });

        fireEvent.change(within(drawer).getByLabelText("修改编码文档.pdf业务域类型 当前业务域：EM"), {
            target: { value: "PP" },
        });

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("personal-1", "501", nextEncoding);
        });
        await waitFor(() => {
            expect(within(drawer).getByText(nextEncoding)).toBeInTheDocument();
        });
    });

    test("normalizes a non-standard uploaded record encoding from selected type and domain", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "历史编码文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.SUCCESS,
            }),
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "202512160001",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValueOnce({ data: [uploadedRecord], total: 1 } as any)
            .mockResolvedValue({ data: [{ ...uploadedRecord, fileEncoding: "SGGF-RPT-PP-202512160001" }], total: 1 } as any);
        jest.mocked(updateFileEncoding).mockResolvedValue({
            ...uploadedRecord,
            fileEncoding: "SGGF-RPT-PP-202512160001",
        } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(getPortalCategoryButton(drawer, "修改历史编码文档.pdf文件分类", "--")).toBeInTheDocument();
        expect(within(drawer).getByLabelText("修改历史编码文档.pdf业务域类型 当前业务域：--")).toHaveDisplayValue("--");

        selectPortalSubcategory(drawer, "修改历史编码文档.pdf文件分类", "--", "报告", "报告 / 报告");

        await waitFor(() => {
            expect(updateFileEncoding).not.toHaveBeenCalled();
        });

        fireEvent.change(within(drawer).getByLabelText("修改历史编码文档.pdf业务域类型 当前业务域：--"), {
            target: { value: "PP" },
        });

        await waitFor(() => {
            expect(updateFileEncoding).toHaveBeenCalledWith("personal-1", "501", "SGGF-RPT-PP-202512160001", "RPT");
        });
    });

    test("shows duplicate encoding error when updating uploaded record classification", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "重复编码文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.SUCCESS,
            }),
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "SGGF-STD-EM-20260600000001",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);
        jest.mocked(updateFileEncoding).mockRejectedValue(new Error("文件编码已存在"));

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        selectPortalSubcategory(drawer, "修改重复编码文档.pdf文件分类", "标准规范 / --", "报告", "报告 / 报告");

        await waitFor(() => {
            expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({
                message: "文件编码已存在",
                severity: NotificationSeverity.ERROR,
            }));
        });
    });

    test("shows selected business domain in upload records before encoding is ready", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "解析中文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.PROCESSING,
            }),
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "",
            fileSubcategoryCode: "STD",
            businessDomainCode: "EM",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");

        expect(within(drawer).getByText("解析中")).toHaveClass("uploadRecordStatusInfo");
        expect(getPortalCategoryButton(drawer, "修改解析中文档.pdf文件分类", "标准规范 / 标准规范")).toBeInTheDocument();
        const businessDomainSelect = within(drawer).getByLabelText("修改解析中文档.pdf业务域类型 当前业务域：EM") as HTMLSelectElement;
        expect(businessDomainSelect).toHaveDisplayValue("EM / 能源");
        expect(businessDomainSelect).toBeDisabled();
    });

    test("shows double dash placeholders for empty uploaded record fields", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "空字段文档.pdf", {
                type: FileType.PDF,
                status: undefined,
            }),
            spaceName: "",
            spaceLevel: undefined,
            folderPathName: "根目录",
            fileEncoding: "",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");

        expect(within(drawer).getAllByText("--").length).toBeGreaterThanOrEqual(5);
        expect(within(drawer).queryByText("-")).not.toBeInTheDocument();
        expect(within(drawer).queryByText("知识库:-")).not.toBeInTheDocument();
        expect(getPortalCategoryButton(drawer, "修改空字段文档.pdf文件分类", "--")).toBeInTheDocument();
        expect(within(drawer).getByLabelText("修改空字段文档.pdf业务域类型 当前业务域：--")).toHaveDisplayValue("--");
        expect(within(drawer).getAllByText("--").length).toBeGreaterThanOrEqual(5);
        expect(within(drawer).getByRole("button", {
            name: "修改空字段文档.pdf标签 当前标签：--",
        })).toBeInTheDocument();
    });

    test("opens an uploaded record tag editor from the current tags", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const uploadedRecord = {
            ...makeFile("501", "标签文档.pdf", {
                type: FileType.PDF,
                status: FileStatus.SUCCESS,
            }),
            spaceName: "设备部",
            spaceLevel: SpaceLevel.PERSONAL,
            folderPathName: "根目录",
            fileEncoding: "SGGF-STD-EM-20260600000001",
            tags: [{ id: 1, name: "能源" }, { id: 2, name: "安全" }],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockResolvedValue({ data: [uploadedRecord], total: 1 } as any);

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(within(drawer).getAllByText("能源").length).toBeGreaterThanOrEqual(1);
        expect(within(drawer).getByText("+1")).toBeInTheDocument();
        fireEvent.click(within(drawer).getByRole("button", {
            name: "修改标签文档.pdf标签 当前标签：能源、安全",
        }));

        const modal = await screen.findByTestId("edit-tags-modal");
        expect(within(modal).getByTestId("edit-tags-space-id")).toHaveTextContent("personal-1");
        expect(within(modal).getByTestId("edit-tags-file-id")).toHaveTextContent("501");
        expect(within(modal).getByTestId("edit-tags-initial-ids")).toHaveTextContent("1,2");

        fireEvent.click(within(modal).getByRole("button", { name: "保存标签" }));

        await waitFor(() => {
            expect(mockUpdateFileTagsApi).toHaveBeenCalledWith("personal-1", "501", [3]);
        });
        await waitFor(() => {
            expect(listMyUploadedFilesApi).toHaveBeenCalledTimes(2);
        });
    });

    test("paginates uploaded records instead of showing only the first page", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const firstPageRecord = {
            ...makeFile("501", "第一页文档.pdf", { type: FileType.PDF }),
            spaceName: "设备部",
            folderPathName: "根目录",
            tags: [],
        };
        const secondPageRecord = {
            ...makeFile("601", "第二页文档.pdf", { type: FileType.PDF }),
            spaceName: "设备部",
            folderPathName: "根目录",
            tags: [],
        };
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        jest.mocked(listMyUploadedFilesApi).mockImplementation(async ({ page }: any = {}) => ({
            data: page === 2 ? [secondPageRecord] : [firstPageRecord],
            total: 25,
        } as any));

        renderWorkbench();

        openMyUploadsFromPortalShell();
        const drawer = await screen.findByTestId("portal-uploaded-files-drawer");
        expect(within(drawer).getByText("第一页文档.pdf")).toBeInTheDocument();

        fireEvent.click(within(drawer).getByRole("button", { name: "下一页" }));

        await waitFor(() => {
            expect(listMyUploadedFilesApi).toHaveBeenCalledWith(expect.objectContaining({ page: 2, pageSize: 20 }));
        });
        expect(await within(drawer).findByText("第二页文档.pdf")).toBeInTheDocument();
    });

    test("selects a local folder in the upload dialog and keeps only root-level files", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");
        const rootFile = new File(["root"], "根层文档.pdf", { type: "application/pdf" });
        const nestedFile = new File(["nested"], "子目录文档.pdf", { type: "application/pdf" });
        Object.defineProperty(rootFile, "webkitRelativePath", { value: "研发资料/根层文档.pdf" });
        Object.defineProperty(nestedFile, "webkitRelativePath", { value: "研发资料/子目录/子目录文档.pdf" });

        fireEvent.change(within(dialog).getByLabelText("选择文件夹"), {
            target: { files: [rootFile, nestedFile] },
        });

        expect(within(dialog).getByText("将创建文件夹：研发资料")).toBeInTheDocument();
        expect(within(dialog).getByText("已选择的文件 (1)")).toBeInTheDocument();
        expect(within(dialog).getByText("根层文档.pdf")).toBeInTheDocument();
        expect(within(dialog).queryByText("子目录文档.pdf")).not.toBeInTheDocument();
        expect(within(dialog).getByText("仅上传所选文件夹根目录下的支持文件，子目录文件不会上传。")).toBeInTheDocument();
    });

    test("defaults upload target to AI recommendation and supports selecting a loaded child folder", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation(({ parent_id }: any) => Promise.resolve(
            parent_id === "101"
                ? { data: [], total: 0 }
                : { data: [folder], total: 1 },
        ) as any);
        jest.mocked(listKnowledgeFolders).mockImplementation(({ parent_id }: any) => Promise.resolve({
            items: parent_id === 101
                ? [{ id: 102, file_name: "子目录", file_type: 0 }]
                : [{ id: 101, file_name: "技术文档", file_type: 0 }],
            total: 1,
        }) as any);

        renderWorkbench();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        fireEvent.click(within(folderRow).getByRole("button", { name: "展开技术文档" }));
        fireEvent.click(screen.getByRole("button", { name: "上传" }));

        const dialog = await screen.findByTestId("portal-upload-dialog");
        expect(within(dialog).getByTestId("selected-upload-folder")).toHaveTextContent("未选择目录（AI推荐）");

        fireEvent.click(within(dialog).getByRole("button", { name: "展开上传目录技术文档" }));
        const childButton = await within(dialog).findByRole("button", { name: "选择上传目录子目录" });
        fireEvent.click(childButton);

        expect(listKnowledgeFolders).toHaveBeenCalledWith(expect.objectContaining({
            space_id: "personal-1",
            parent_id: 101,
        }));
        expect(within(dialog).getByTestId("selected-upload-folder")).toHaveTextContent("子目录");
    });

    test("uploads selected files and opens upload records without entering review", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const registeredFile = makeFile("501", "测试文档.pdf", {
            type: FileType.PDF,
            size: 2048,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(uploadFileToServerApi).mockResolvedValue({ file_path: "/tmp/测试文档.pdf" } as any);
        jest.mocked(addFilesApi).mockResolvedValue([registeredFile] as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");
        const file = new File(["pdf"], "测试文档.pdf", { type: "application/pdf" });
        fireEvent.change(within(dialog).getByLabelText("选择文件"), {
            target: { files: [file] },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: "上传" }));

        await waitFor(() => {
            expect(uploadFileToServerApi).toHaveBeenCalledWith("personal-1", file);
        });
        expect(addFilesApi).toHaveBeenCalledWith("personal-1", {
            file_path: ["/tmp/测试文档.pdf"],
            parent_id: null,
            upload_batch_key: expect.any(String),
        });
        expect(getSimilarCandidatesApi).not.toHaveBeenCalled();
        expect(linkAsNewVersionApi).not.toHaveBeenCalled();
        expect(screen.queryByTestId("portal-upload-review-dialog")).not.toBeInTheDocument();
        expect(await screen.findByTestId("portal-uploaded-files-drawer")).toBeInTheDocument();
    });

    test("creates a destination folder for folder upload before opening upload records", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        const createdFolder = makeFile("777", "研发资料", {
            type: FileType.FOLDER,
        });
        const registeredFile = makeFile("778", "根层文档.pdf", {
            type: FileType.PDF,
            parentId: "777",
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(listKnowledgeFolders).mockResolvedValue({ items: [], total: 0 } as any);
        jest.mocked(createFolderApi).mockResolvedValue(createdFolder as any);
        jest.mocked(uploadFileToServerApi).mockResolvedValue({ file_path: "/tmp/根层文档.pdf" } as any);
        jest.mocked(addFilesApi).mockResolvedValue([registeredFile] as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");
        const rootFile = new File(["root"], "根层文档.pdf", { type: "application/pdf" });
        Object.defineProperty(rootFile, "webkitRelativePath", { value: "研发资料/根层文档.pdf" });

        fireEvent.change(within(dialog).getByLabelText("选择文件夹"), {
            target: { files: [rootFile] },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: "文件分类 当前选择：AI 自动生成" }));
        const categoryTree = within(dialog).getByRole("tree", { name: "文件分类" });
        fireEvent.click(within(categoryTree).getByRole("button", { name: "报告" }));
        fireEvent.click(within(categoryTree).getByRole("button", { name: "报告 / 报告" }));
        fireEvent.click(within(dialog).getByRole("button", { name: "上传" }));

        await waitFor(() => {
            expect(createFolderApi).toHaveBeenCalledWith("personal-1", {
                name: "研发资料",
                parent_id: null,
            });
        });
        expect(uploadFileToServerApi).toHaveBeenCalledWith("personal-1", rootFile, "根层文档.pdf");
        expect(addFilesApi).toHaveBeenCalledWith("personal-1", {
            file_path: ["/tmp/根层文档.pdf"],
            parent_id: 777,
            file_category_code: "RPT",
            file_subcategory_code: "RPT",
            upload_batch_key: expect.any(String),
        });
        expect(getSimilarCandidatesApi).not.toHaveBeenCalled();
        expect(screen.queryByTestId("portal-upload-review-dialog")).not.toBeInTheDocument();
        expect(await screen.findByTestId("portal-uploaded-files-drawer")).toBeInTheDocument();
    });

    test("blocks folder upload when the target directory already has the same folder name", async () => {
        const personalSpace = makeSpace("personal-1", "设备部", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(listKnowledgeFolders).mockResolvedValue({
            items: [{ id: 900, file_name: "研发资料", file_type: 0 }],
            total: 1,
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "上传" }));
        const dialog = await screen.findByTestId("portal-upload-dialog");
        const rootFile = new File(["root"], "根层文档.pdf", { type: "application/pdf" });
        Object.defineProperty(rootFile, "webkitRelativePath", { value: "研发资料/根层文档.pdf" });

        fireEvent.change(within(dialog).getByLabelText("选择文件夹"), {
            target: { files: [rootFile] },
        });
        fireEvent.click(within(dialog).getByRole("button", { name: "文件分类 当前选择：AI 自动生成" }));
        const categoryTree = within(dialog).getByRole("tree", { name: "文件分类" });
        fireEvent.click(within(categoryTree).getByRole("button", { name: "报告" }));
        fireEvent.click(within(categoryTree).getByRole("button", { name: "报告 / 报告" }));
        fireEvent.click(within(dialog).getByRole("button", { name: "上传" }));

        await waitFor(() => {
            expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({
                message: "该位置已存在同名文件夹「研发资料」",
            }));
        });
        expect(createFolderApi).not.toHaveBeenCalled();
        expect(uploadFileToServerApi).not.toHaveBeenCalled();
        expect(screen.queryByTestId("portal-upload-review-dialog")).not.toBeInTheDocument();
    });

    test("imports a web link from the portal action and keeps online document placeholder unavailable", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const createdWebFile = makeFile("web-99", "示例页面", {
            type: FileType.MD,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(importWebLinkApi).mockResolvedValue(createdWebFile as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "网页链接" }));
        fireEvent.change(screen.getByPlaceholderText("https://example.com/page"), {
            target: { value: "https://example.com/docs" },
        });
        fireEvent.change(screen.getByPlaceholderText("留空则自动读取网页标题"), {
            target: { value: "示例页面" },
        });
        fireEvent.click(screen.getByRole("button", { name: "导入" }));

        await waitFor(() => {
            expect(importWebLinkApi).toHaveBeenCalledWith("personal-1", {
                url: "https://example.com/docs",
                title: "示例页面",
                parent_id: null,
            });
        });
        expect(await screen.findByText("示例页面")).toBeInTheDocument();

        fireEvent.click(screen.getByRole("button", { name: "在线创建文档" }));

        expect(mockShowToast).toHaveBeenCalledWith(expect.objectContaining({
            message: "暂未开放",
        }));
        expect(batchDownloadApi).not.toHaveBeenCalled();
        expect(batchDeleteApi).not.toHaveBeenCalled();
        expect(batchRetryApi).not.toHaveBeenCalled();
    });

    test("reloads the portal file tree with selected status filters", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);

        renderWorkbench();

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                cursor: null,
                page_size: 20,
            }));
        });

        fireEvent.click(screen.getByRole("button", { name: "筛选" }));
        fireEvent.click(screen.getByRole("button", { name: "成功" }));

        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                cursor: null,
                page_size: 20,
                file_status: [2],
            }));
        });
    });

    test("loads the next root file batch with the returned cursor", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const firstFile = makeFile("201", "第一页.md");
        const secondFile = makeFile("202", "第二页.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation((params: any) => Promise.resolve(
            params?.cursor === "root-cursor-2"
                ? { data: [secondFile], page_size: 20, has_more: false, next_cursor: null }
                : { data: [firstFile], page_size: 20, has_more: true, next_cursor: "root-cursor-2" },
        ) as any);

        renderWorkbench();

        const workspace = await screen.findByTestId("portal-file-workspace");
        expect(await within(workspace).findByText("第一页.md")).toBeInTheDocument();
        expect(within(workspace).getByTestId("portal-directory-file-count")).toHaveTextContent("当前页共 1 个文件");
        fireEvent.click(within(workspace).getByRole("button", { name: "下一页" }));

        expect(await within(workspace).findByText("第二页.md")).toBeInTheDocument();
        expect(within(workspace).getByTestId("portal-directory-file-count")).toHaveTextContent("当前页共 1 个文件");
        expect(within(workspace).queryByText("第一页.md")).not.toBeInTheDocument();
        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                cursor: "root-cursor-2",
                page_size: 20,
            }));
        });
        expect(jest.mocked(getSpaceChildrenApi).mock.calls.some(([params]) => params?.page === 2)).toBe(false);

        fireEvent.click(within(workspace).getByRole("button", { name: "上一页" }));
        expect(await within(workspace).findByText("第一页.md")).toBeInTheDocument();
        expect(within(workspace).queryByText("第二页.md")).not.toBeInTheDocument();
    });

    test.each([false, true])("目录等待路径和文件接口期间不闪空态，成功空结果=%s", async (empty) => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        const folder = makeFile("301", "天气", { type: FileType.FOLDER });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        let resolvePath!: (value: Array<{ id: string; name: string }>) => void;
        let resolveChildren!: (value: any) => void;
        jest.mocked(getFolderParentPathApi).mockReturnValue(new Promise((resolve) => { resolvePath = resolve; }));
        const children = new Promise<any>((resolve) => { resolveChildren = resolve; });
        jest.mocked(getSpaceChildrenApi).mockImplementation((params) => params.parent_id
            ? children
            : Promise.resolve({ data: [folder], has_more: false } as any));
        renderWorkbench();
        const workspace = await screen.findByTestId("portal-file-workspace");
        fireEvent.click(await within(workspace).findByRole("button", { name: "打开天气" }));
        await waitFor(() => expect(getFolderParentPathApi).toHaveBeenCalled());
        expect(within(workspace).queryByAltText("empty")).not.toBeInTheDocument();
        expect(within(workspace).getByText(/com_knowledge.loading|Loading/)).toBeInTheDocument();
        expect(within(workspace).queryByText("当前页共 0 个文件")).not.toBeInTheDocument();
        await act(async () => { resolvePath([{ id: "301", name: "天气" }]); });
        expect(within(workspace).queryByAltText("empty")).not.toBeInTheDocument();
        expect(within(workspace).getByText(/com_knowledge.loading|Loading/)).toBeInTheDocument();
        await act(async () => {
            resolveChildren({ data: empty ? [] : [makeFile("401", "天气预报.md", { parentId: "301" })], has_more: false });
        });
        if (empty) {
            expect(await within(workspace).findByAltText("empty")).toBeInTheDocument();
            expect(within(workspace).getByTestId("portal-directory-file-count")).toHaveTextContent("当前页共 0 个文件");
        } else {
            expect(await within(workspace).findByText("天气预报.md")).toBeInTheDocument();
            expect(within(workspace).queryByAltText("empty")).not.toBeInTheDocument();
        }
    });

    test("目录加载失败不显示空目录，重试成功恢复文件", async () => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        const folder = makeFile("301", "天气", { type: FileType.FOLDER });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        let failed = false;
        jest.mocked(getSpaceChildrenApi).mockImplementation((params) => {
            if (!params.parent_id) return Promise.resolve({ data: [folder], has_more: false } as any);
            if (!failed) {
                failed = true;
                return Promise.reject(new Error("目录请求失败"));
            }
            return Promise.resolve({ data: [makeFile("401", "天气预报.md", { parentId: "301" })], has_more: false } as any);
        });
        renderWorkbench();
        const workspace = await screen.findByTestId("portal-file-workspace");
        fireEvent.click(await within(workspace).findByRole("button", { name: "打开天气" }));
        expect(await within(workspace).findByRole("alert")).toHaveTextContent("文件夹加载失败");
        expect(within(workspace).queryByAltText("empty")).not.toBeInTheDocument();
        fireEvent.click(within(workspace).getByRole("button", { name: "重试加载" }));
        expect(await within(workspace).findByText("天气预报.md")).toBeInTheDocument();
        expect(within(workspace).queryByRole("alert")).not.toBeInTheDocument();
    });

    test("loads the next folder file batch with the folder cursor", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("301", "规章目录", { type: FileType.FOLDER });
        const firstChild = makeFile("401", "目录第一页.md", { parentId: "301" });
        const secondChild = makeFile("402", "目录第二页.md", { parentId: "301" });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockImplementation((params: any) => {
            if (params?.parent_id === "301" && params?.cursor === "folder-cursor-2") {
                return Promise.resolve({ data: [secondChild], page_size: 20, has_more: false, next_cursor: null }) as any;
            }
            if (params?.parent_id === "301") {
                return Promise.resolve({ data: [firstChild], page_size: 20, has_more: true, next_cursor: "folder-cursor-2" }) as any;
            }
            return Promise.resolve({ data: [folder], page_size: 20, has_more: false, next_cursor: null }) as any;
        });

        renderWorkbench();

        const workspace = await screen.findByTestId("portal-file-workspace");
        fireEvent.click(await within(workspace).findByRole("button", { name: "打开规章目录" }));
        expect(await within(workspace).findByText("目录第一页.md")).toBeInTheDocument();
        expect(within(workspace).getByTestId("portal-directory-file-count")).toHaveTextContent("当前页共 1 个文件");

        fireEvent.click(within(workspace).getByRole("button", { name: "下一页" }));

        expect(await within(workspace).findByText("目录第二页.md")).toBeInTheDocument();
        expect(within(workspace).getByTestId("portal-directory-file-count")).toHaveTextContent("当前页共 1 个文件");
        expect(within(workspace).queryByText("目录第一页.md")).not.toBeInTheDocument();
        await waitFor(() => {
            expect(getSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                parent_id: "301",
                cursor: "folder-cursor-2",
                page_size: 20,
            }));
        });
        expect(jest.mocked(getSpaceChildrenApi).mock.calls.some(([params]) => params?.parent_id === "301" && params?.page === 2)).toBe(false);

        fireEvent.click(within(workspace).getByRole("button", { name: "上一页" }));
        expect(await within(workspace).findByText("目录第一页.md")).toBeInTheDocument();
        expect(within(workspace).queryByText("目录第二页.md")).not.toBeInTheDocument();
    });

    test("search requests include selected status filters", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);

        renderWorkbench();

        fireEvent.click(await screen.findByRole("button", { name: "筛选" }));
        fireEvent.click(screen.getByRole("button", { name: "失败" }));

        const input = await screen.findByPlaceholderText("Search in current knowledge space");
        fireEvent.change(input, { target: { value: "后端" } });
        expect(searchSpaceChildrenApi).not.toHaveBeenCalled();

        await waitFor(() => {
            expect(searchSpaceChildrenApi).toHaveBeenCalledWith(expect.objectContaining({
                space_id: "personal-1",
                keyword: "后端",
                page: 1,
                page_size: 20,
                file_status: [3],
            }));
        });
    });

    test("批量覆盖标签立即替换旧标签，不等待后台刷新", async () => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        const file = makeFile("201", "覆盖测试.md", { tags: [{ id: 1, name: "旧标签" }] });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [file], total: 1 } as any);
        renderWorkbench();
        const row = await screen.findByTestId("file-tree-row-201");
        await screen.findAllByText("旧标签");
        fireEvent.click(within(row).getByRole("checkbox"));
        fireEvent.click(screen.getByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i }));
        fireEvent.click(await screen.findByText(/批量编辑标签|Batch edit tags|com_knowledge\.batch_edit_tags/i));
        jest.mocked(getSpaceChildrenApi).mockReturnValue(new Promise(() => {}));
        fireEvent.click(await screen.findByRole("button", { name: "覆盖标签" }));
        expect((await screen.findAllByText("新标签")).length).toBeGreaterThan(0);
        expect(screen.queryAllByText("旧标签")).toHaveLength(0);
    });

    test.each([false, true])("刷新事件同步文件状态并保留搜索条件（搜索：%s）", async (searching) => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        const file = makeFile("201", "待同步.md");
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [file], total: 1 } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({ data: [file], total: 1 } as any);
        renderWorkbench();
        await screen.findByText("待同步.md");
        const input = await screen.findByPlaceholderText("com_knowledge.search_in_current_space");
        if (searching) {
            fireEvent.change(input, { target: { value: "待同步" } });
            fireEvent.keyDown(input, { key: "Enter" });
            await waitFor(() => expect(searchSpaceChildrenApi).toHaveBeenCalled());
        }
        const updated = { ...file, name: "已同步.md", hasPendingPublishApproval: true };
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({ data: [updated], total: 1 } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({ data: [updated], total: 1 } as any);
        act(() => {
            window.dispatchEvent(new CustomEvent("knowledge-space-files:refresh", {
                detail: { spaceId: "personal-1" },
            }));
        });
        expect(await screen.findByText("已同步.md")).toBeInTheDocument();
        expect(screen.getByTitle("com_knowledge.edit_tags")).toBeDisabled();
        expect(input).toHaveValue(searching ? "待同步" : "");
        expect(screen.queryByText("待同步.md")).not.toBeInTheDocument();
    });

    test.each(["清空", "新搜索"])("过期搜索失败不覆盖%s后的界面", async (action) => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [makeFile("201", "正常文件.md")], total: 1,
        } as any);
        let rejectOld: (error: Error) => void = () => undefined;
        const pending = new Promise<never>((_resolve, reject) => { rejectOld = reject; });
        jest.mocked(searchSpaceChildrenApi).mockImplementation((params) => params.keyword === "旧搜索"
            ? pending
            : Promise.resolve({ data: [makeFile("202", "新结果.md")], total: 1 } as any));
        renderWorkbench();
        await screen.findByText("正常文件.md");
        const input = await screen.findByPlaceholderText(/Search in current knowledge space|com_knowledge.search_in_current_space/);
        fireEvent.change(input, { target: { value: "旧搜索" } });
        fireEvent.keyDown(input, { key: "Enter" });
        await waitFor(() => expect(searchSpaceChildrenApi).toHaveBeenCalled());
        fireEvent.change(input, { target: { value: action === "清空" ? "" : "新搜索" } });
        fireEvent.keyDown(input, { key: "Enter" });
        const expectedName = action === "清空" ? "正常文件.md" : "新结果.md";
        await screen.findByText(expectedName);
        await act(async () => { rejectOld(new Error("旧请求失败")); });
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
        expect(screen.getByText(expectedName)).toBeInTheDocument();
    });

    test("搜索失败显示重试，成功空结果才显示无匹配文件", async () => {
        const space = makeSpace("personal-1", "我的技术文档", { role: SpaceRole.ADMIN });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [], departmentSpaces: [], teamSpaces: [], personalSpaces: [space],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [makeFile("201", "正常文件.md")], total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockRejectedValue(new Error("unsupported entry type"));
        renderWorkbench();
        await screen.findByText("正常文件.md");
        const input = await screen.findByPlaceholderText(/Search in current knowledge space|com_knowledge.search_in_current_space/);
        fireEvent.change(input, { target: { value: "北京" } });
        fireEvent.keyDown(input, { key: "Enter" });
        expect(await screen.findByRole("alert")).toHaveTextContent("搜索失败，请重试");
        expect(screen.queryByAltText("empty")).not.toBeInTheDocument();
        expect(screen.queryByText(/当前页共 0 个文件/)).not.toBeInTheDocument();
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({ data: [], total: 0 } as any);
        fireEvent.click(screen.getByRole("button", { name: "重试搜索" }));
        await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
        expect(await screen.findByAltText("empty")).toBeInTheDocument();
        expect(input).toHaveValue("北京");
        expect(searchSpaceChildrenApi).toHaveBeenLastCalledWith(expect.objectContaining({
            space_id: "personal-1", keyword: "北京", tag_ids: [], page: 1,
        }));
        fireEvent.change(input, { target: { value: "" } });
        expect(await screen.findByText("正常文件.md")).toBeInTheDocument();
    });

    test("searches files as a flat result list and restores tree when keyword is cleared", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const rootFile = makeFile("201", "后端开发.md");
        const matchedFile = makeFile("401", "搜索结果.md", {
            status: FileStatus.FAILED,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [rootFile],
            total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [matchedFile],
            total: 1,
        } as any);

        renderWorkbench();

        expect(await screen.findByText("后端开发.md")).toBeInTheDocument();

        const input = await screen.findByPlaceholderText("Search in current knowledge space");
        fireEvent.change(input, { target: { value: "搜索" } });
        fireEvent.keyDown(input, { key: "Enter" });

        expect(await screen.findByText("搜索结果.md")).toBeInTheDocument();
        expect(screen.queryByText("后端开发.md")).not.toBeInTheDocument();

        fireEvent.change(input, { target: { value: "" } });

        expect(await screen.findByText("后端开发.md")).toBeInTheDocument();
        expect(screen.queryByText("搜索结果.md")).not.toBeInTheDocument();
    });

    test("keeps search keyword and results after editing tags in search results", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const rootFile = makeFile("201", "后端开发.md");
        const matchedFile = makeFile("401", "搜索结果.md", {
            tags: [{ id: 1, name: "旧标签" }],
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [rootFile],
            total: 1,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [matchedFile],
            total: 1,
        } as any);

        renderWorkbench();

        expect(await screen.findByText("后端开发.md")).toBeInTheDocument();

        const input = await screen.findByPlaceholderText("com_knowledge.search_in_current_space");
        fireEvent.change(input, { target: { value: "搜索" } });
        fireEvent.keyDown(input, { key: "Enter" });

        expect(await screen.findByText("搜索结果.md")).toBeInTheDocument();
        expect(screen.queryByText("后端开发.md")).not.toBeInTheDocument();

        jest.mocked(getSpaceChildrenApi).mockClear();
        jest.mocked(searchSpaceChildrenApi).mockClear();

        fireEvent.click(screen.getByTitle("com_knowledge.edit_tags"));
        fireEvent.click(await screen.findByRole("button", { name: "保存标签" }));

        await waitFor(() => {
            expect(mockUpdateFileTagsApi).toHaveBeenCalledWith("personal-1", "401", [3]);
        });

        expect(input).toHaveValue("搜索");
        expect(screen.getByText("搜索结果.md")).toBeInTheDocument();
        expect(screen.queryByText("后端开发.md")).not.toBeInTheDocument();
        expect(getSpaceChildrenApi).not.toHaveBeenCalled();
        expect(searchSpaceChildrenApi).not.toHaveBeenCalled();

        fireEvent.click(screen.getByTitle("com_knowledge.edit_tags"));
        const reopened = await screen.findByTestId("edit-tags-modal");
        expect(within(reopened).getByTestId("edit-tags-initial-ids")).toHaveTextContent("3");
    });

    test("deletes a file from search results through the backend", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const matchedFile = makeFile("401", "搜索结果.md", {
            status: FileStatus.SUCCESS,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [],
            total: 0,
        } as any);
        jest.mocked(searchSpaceChildrenApi).mockResolvedValue({
            data: [matchedFile],
            total: 1,
        } as any);

        renderWorkbench();

        const input = await screen.findByPlaceholderText("Search in current knowledge space");
        fireEvent.change(input, { target: { value: "搜索" } });

        expect(await screen.findByText("搜索结果.md")).toBeInTheDocument();

        const resultRow = await screen.findByTestId("file-tree-row-401");
        fireEvent.mouseEnter(resultRow);
        const rowButtons = within(resultRow).getAllByRole("button");
        fireEvent.click(rowButtons[rowButtons.length - 1]);
        fireEvent.click(await screen.findByText(/删除|delete|com_knowledge\.delete/i));

        await waitFor(() => {
            expect(batchDeleteApi).toHaveBeenCalledWith("personal-1", {
                file_ids: [401],
                folder_ids: undefined,
            });
        });
        await waitFor(() => {
            expect(screen.queryByText("搜索结果.md")).not.toBeInTheDocument();
        });
    });

    test("runs remaining batch actions for selected files and folders", async () => {
        const personalSpace = makeSpace("personal-1", "我的技术文档", {
            role: SpaceRole.ADMIN,
        });
        const folder = makeFile("101", "技术文档", {
            type: FileType.FOLDER,
            successFileNum: 0,
            fileNum: 1,
        });
        const failedFile = makeFile("201", "失败文档.md", {
            status: FileStatus.FAILED,
        });
        jest.mocked(getGroupedSpacesApi).mockResolvedValue({
            publicSpaces: [],
            departmentSpaces: [],
            teamSpaces: [],
            personalSpaces: [personalSpace],
        } as any);
        jest.mocked(getSpaceChildrenApi).mockResolvedValue({
            data: [folder, failedFile],
            total: 2,
        } as any);

        renderWorkbench();

        await screen.findByTestId("portal-file-workspace");
        expect(screen.queryByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).not.toBeInTheDocument();

        const folderRow = await screen.findByTestId("file-tree-row-101");
        const fileRow = screen.getByTestId("file-tree-row-201");
        fireEvent.click(within(folderRow).getByRole("checkbox"));
        fireEvent.click(within(fileRow).getByRole("checkbox"));

        expect(await screen.findByRole("button", { name: /批量操作|Batch operation|com_knowledge\.batch_operation/i })).toBeEnabled();
        expect(screen.queryByRole("button", { name: /批量下载|Batch download|com_knowledge\.batch_download|^download$/i })).not.toBeInTheDocument();
        expect(batchDownloadApi).not.toHaveBeenCalled();

        fireEvent.click(screen.getByRole("button", { name: /批量重试|Batch retry|com_knowledge\.batch_retry|^retry$/i }));
        await waitFor(() => {
            expect(batchRetryApi).toHaveBeenCalledWith("personal-1", [101, 201]);
        });

        const refreshedFolderRow = await screen.findByTestId("file-tree-row-101");
        const refreshedFileRow = screen.getByTestId("file-tree-row-201");
        fireEvent.click(within(refreshedFolderRow).getByRole("checkbox"));
        fireEvent.click(within(refreshedFileRow).getByRole("checkbox"));
        fireEvent.click(screen.getByRole("button", { name: /批量删除|Batch delete|com_knowledge\.batch_delete|^delete$/i }));
        await waitFor(() => {
            expect(batchDeleteApi).toHaveBeenCalledWith("personal-1", {
                file_ids: [201],
                folder_ids: [101],
            });
        });
    });
});
