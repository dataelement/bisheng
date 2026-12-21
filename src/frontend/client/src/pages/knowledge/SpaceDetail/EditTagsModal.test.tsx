import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { FileStatus, FileType, type KnowledgeFile, updateFileTagsApi, addSpaceTagApi } from "~/api/knowledge";
import { canBatchEditFileTags, canEditFileTags } from "../knowledgeUtils";
import { EditTagsModal } from "./EditTagsModal";

jest.mock("~/api/knowledge", () => ({
    ...jest.requireActual("~/api/knowledge"),
    getSpaceTagsApi: async () => [{ id: 5, name: "财务" }],
    updateFileTagsApi: jest.fn(),
    addSpaceTagApi: jest.fn(async () => ({ id: 6, name: "合同" })),
}));
jest.mock("~/hooks", () => ({ useLocalize: () => (key: string) => key }));
jest.mock("~/Providers", () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock("~/utils", () => ({ getFullWidthLength: (value: string) => value.length }));
jest.mock("~/components/ui", () => {
    const Panel = ({ children }: { children: ReactNode }) => <div>{children}</div>;
    return { Dialog: Panel, DialogContent: Panel, DialogHeader: Panel, DialogTitle: Panel,
        DialogFooter: Panel, Button: "button" };
});

function openTags(canManageSpaceTags: boolean) {
    render(
        <QueryClientProvider client={new QueryClient()}>
            <EditTagsModal isOpen onClose={jest.fn()} spaceId="1" fileId="2" canManageSpaceTags={canManageSpaceTags} />
        </QueryClientProvider>,
    );
}

test("file editing requires a grant for each formal file", () => {
    const file = { id: "2", type: FileType.PDF, status: FileStatus.SUCCESS } as KnowledgeFile;
    expect(canEditFileTags(file, true)).toBe(true);
    expect(canEditFileTags(file, false)).toBe(false);
    expect(canEditFileTags({ ...file, type: FileType.FOLDER }, true)).toBe(false);
    expect(canEditFileTags({ ...file, isDeleting: true }, true)).toBe(false);
    expect(canEditFileTags({ ...file, status: FileStatus.UPLOADING }, true)).toBe(false);
});

test("batch tagging requires edit access to every selected file", () => {
    const files = ["2", "3"].map(id => ({ id, type: FileType.PDF, status: FileStatus.SUCCESS } as KnowledgeFile));
    expect(canBatchEditFileTags(files, new Set(["2"]))).toBe(false);
    expect(canBatchEditFileTags(files, new Set(["2", "3"]))).toBe(true);
    expect(canBatchEditFileTags([], new Set<string>())).toBe(false);
});

test("a file editor can apply an existing tag without managing space tags", async () => {
    openTags(false);
    fireEvent.click(await screen.findByText("财务"));
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByTitle("com_knowledge.delete")).toBeNull();
    fireEvent.click(screen.getByText("com_knowledge.confirm"));
    await waitFor(() => expect(updateFileTagsApi).toHaveBeenCalledWith("1", "2", [5]));
    expect(addSpaceTagApi).not.toHaveBeenCalled();
});

test("an editor of both space and file can create and apply a tag", async () => {
    openTags(true);
    await screen.findByText("财务");
    expect(screen.getByTitle("com_knowledge.delete")).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "合同" } });
    fireEvent.click(screen.getByText("com_knowledge.confirm"));
    await waitFor(() => expect(updateFileTagsApi).toHaveBeenCalledWith("1", "2", [6]));
    expect(addSpaceTagApi).toHaveBeenCalledWith("1", "合同");
});
