import type { FileMutationItemResult } from "~/api/knowledge";
import { handleUploadMutationFeedback } from "./stageUploadFeedback";

const invalid = (inputId: string, errorCode: number, errorMessage: string): FileMutationItemResult => ({
    inputId, resourceType: "file", decision: "invalid", errorCode, errorMessage,
});

function feedback(items: FileMutationItemResult[]) {
    const showToast = jest.fn();
    const localize = (key: string, options?: Record<string, unknown>) => key + (options?.[0] ?? "");
    const refresh = handleUploadMutationFeedback(
        "493", { invalid: items, directFiles: [], pending: [] }, localize, showToast,
        new Map([["id-a", "minutes/a.txt"]]),
    );
    return { refresh, showToast };
}

test("a deleted destination produces one notice and requests a refresh", () => {
    const { refresh, showToast } = feedback(["id-a", "id-b", "id-c"].map(id =>
        invalid(id, 18074, "The destination folder is being deleted or is in the recycle bin."),
    ));
    expect(refresh).toBe(true);
    expect(showToast).toHaveBeenCalledTimes(1);
    expect(showToast).toHaveBeenCalledWith(expect.objectContaining({ message: "com_knowledge.folder_missing" }));
});

test("unrelated state failures use the file name and never expose a stage id", () => {
    const { refresh, showToast } = feedback([invalid("id-a", 18074, "Other"), invalid("id-b", 18077, "Conflict")]);
    expect(refresh).toBe(false);
    expect(showToast.mock.calls.map(([toast]) => toast.message)).toEqual([
        "com_knowledge.file_upload_failed_with_reasonminutes/a.txt",
        "com_knowledge.file_register_failed",
    ]);
});
