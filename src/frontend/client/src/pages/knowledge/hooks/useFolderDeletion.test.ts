import { act, cleanup, renderHook } from "@testing-library/react";
import { FileType, getFolderDeletionStatusesApi, type FolderDeletionStateItem, type KnowledgeFile } from "~/api/knowledge";
import { useFolderDeletion } from "./useFolderDeletion";

jest.mock("~/api/knowledge", () => ({
    ...jest.requireActual("~/api/knowledge"),
    getFolderDeletionStatusesApi: jest.fn(),
}));

jest.mock("~/hooks", () => ({ useLocalize: () => (key: string) => key }));
jest.mock("~/Providers", () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock("~/hooks/useEffectiveQuota", () => {
    const refreshQuota = jest.fn();
    return { useRefreshEffectiveQuota: () => refreshQuota };
});
jest.mock("./useFileManager", () => ({ dispatchKnowledgeSpaceFilesRefresh: jest.fn() }));
jest.mock("./fileMutationUtils", () => ({ dispatchFileChangeApprovalRefresh: jest.fn() }));

const queryStatus = jest.mocked(getFolderDeletionStatusesApi);
const options = { serverEnabled: true, enabled: true, identityKey: "user", spaceId: "1", folderId: "10" };
const folder: KnowledgeFile = {
    id: "11",
    type: FileType.FOLDER,
    name: "Subfolder",
    path: "",
    spaceId: options.spaceId,
    tags: [],
    createdAt: "",
    updatedAt: "",
};

const advance = (ms: number) => act(async () => {
    await jest.advanceTimersByTimeAsync(ms);
});

describe("folder deletion polling", () => {
    let visibilityState: DocumentVisibilityState;
    beforeEach(() => {
        jest.useFakeTimers();
        visibilityState = "visible";
        jest.spyOn(document, "visibilityState", "get").mockImplementation(() => visibilityState);
        queryStatus.mockResolvedValue([]);
    });

    afterEach(() => {
        cleanup();
        jest.useRealTimers();
        jest.restoreAllMocks();
    });

    it("checks immediately on entry and deletion, then polls at the current cadence", async () => {
        const { result } = renderHook(() => useFolderDeletion(options));
        expect(queryStatus).toHaveBeenCalledTimes(1);

        await advance(29_999);
        expect(queryStatus).toHaveBeenCalledTimes(1);
        await advance(1);
        expect(queryStatus).toHaveBeenCalledTimes(2);

        await act(async () => { result.current.begin(options.spaceId, [folder], options.folderId); });
        expect(queryStatus).toHaveBeenCalledTimes(3);
        expect(queryStatus.mock.lastCall?.[1]).toContain(folder.id);

        await advance(2_999);
        expect(queryStatus).toHaveBeenCalledTimes(3);
        await advance(1);
        expect(queryStatus).toHaveBeenCalledTimes(4);

        act(() => result.current.finish(options.spaceId, [folder.id]));
        await advance(29_999);
        expect(queryStatus).toHaveBeenCalledTimes(4);
        await advance(1);
        expect(queryStatus).toHaveBeenCalledTimes(5);
    });

    it("suspends checks in the background and checks immediately on visibility or space changes", async () => {
        const { rerender } = renderHook(useFolderDeletion, { initialProps: options });
        await advance(0);
        expect(queryStatus).toHaveBeenCalledTimes(1);

        visibilityState = "hidden";
        act(() => { document.dispatchEvent(new Event("visibilitychange")); });
        await advance(60_000);
        expect(queryStatus).toHaveBeenCalledTimes(1);

        visibilityState = "visible";
        await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
        expect(queryStatus).toHaveBeenCalledTimes(2);

        rerender({ ...options, spaceId: "2", folderId: "20" });
        expect(queryStatus.mock.lastCall?.slice(0, 2)).toEqual(["2", ["20"]]);
        await advance(0);
    });

    it("queues a check for a new deletion while a previous check is in flight", async () => {
        let resolveCheck!: (items: FolderDeletionStateItem[]) => void;
        queryStatus.mockReturnValueOnce(new Promise((resolve) => { resolveCheck = resolve; }));
        const { result } = renderHook(() => useFolderDeletion(options));

        act(() => { result.current.begin(options.spaceId, [folder]); });
        expect(queryStatus).toHaveBeenCalledTimes(1);

        await act(async () => { resolveCheck([]); });
        expect(queryStatus).toHaveBeenCalledTimes(2);
        expect(queryStatus.mock.lastCall?.[1]).toContain(folder.id);
    });

    it("uses the active cadence when a status check discovers an unresolved deletion", async () => {
        queryStatus.mockResolvedValueOnce([
            { folder_id: 10, operation_id: "operation", state: "unknown", can_reconcile: false },
        ]);
        renderHook(() => useFolderDeletion(options));
        await advance(0);
        expect(queryStatus).toHaveBeenCalledTimes(1);
        await advance(3_000);
        expect(queryStatus).toHaveBeenCalledTimes(2);
    });
});
