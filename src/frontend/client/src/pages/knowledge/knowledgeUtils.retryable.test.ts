import { FileStatus, FileType, type KnowledgeFile } from "~/api/knowledge";

import { isKnowledgeFileReparseRetryable } from "./knowledgeUtils";

function file(status: FileStatus, type: FileType = FileType.PDF): KnowledgeFile {
    return { status, type } as KnowledgeFile;
}

function folder(overrides: Partial<KnowledgeFile> = {}): KnowledgeFile {
    return { status: FileStatus.SUCCESS, type: FileType.FOLDER, ...overrides } as KnowledgeFile;
}

describe("isKnowledgeFileReparseRetryable", () => {
    it("allows failed and timed-out files to be reparsed", () => {
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.FAILED))).toBe(true);
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.TIMEOUT))).toBe(true);
    });

    it("does not allow content-violating files to be reparsed", () => {
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.VIOLATION))).toBe(false);
    });

    it("does not allow successful, processing or unknown files to be reparsed", () => {
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.SUCCESS))).toBe(false);
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.PROCESSING))).toBe(false);
        expect(isKnowledgeFileReparseRetryable(file(FileStatus.WAITING))).toBe(false);
    });

    it("keeps folder retry based on the existing success ratio", () => {
        expect(isKnowledgeFileReparseRetryable(folder({ successFileNum: 1, fileNum: 2 }))).toBe(true);
        expect(isKnowledgeFileReparseRetryable(folder({ successFileNum: 2, fileNum: 2 }))).toBe(false);
        expect(isKnowledgeFileReparseRetryable(folder({ successFileNum: 0, fileNum: 2, folderStatsLoading: true }))).toBe(false);
        expect(isKnowledgeFileReparseRetryable(folder({ successFileNum: 0, fileNum: 2, folderStatsError: true }))).toBe(false);
    });
});
