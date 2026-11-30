/**
 * Folder-upload skips must name what was dropped.
 *
 * A picked directory that mixes one document with a few build scripts reported
 * only "2 files skipped for unsupported format", which reads like a failed
 * upload: nothing said the two `.sh` scripts next to the `.md` were the cause.
 * These tests pin the names that message now carries.
 */
import { filterFolderUploadFiles, formatSkippedNames } from "./knowledgeUtils";

function file(path: string, size = 16): File {
    const name = path.split("/").pop() as string;
    const picked = new File(["x".repeat(size)], name);
    Object.defineProperty(picked, "webkitRelativePath", { value: path });
    return picked;
}

const allowed = ["md", "pdf", "docx", "png"] as const;

describe("folder upload filtering", () => {
    it("names the files dropped for an unsupported extension", () => {
        const result = filterFolderUploadFiles(
            [file("docs/readme.md"), file("docs/nexus-upload.sh"), file("docs/make-bundle.sh")],
            { allowedExtensions: allowed, maxSizeMB: 10 },
        );
        expect(result.valid.map((item) => item.name)).toEqual(["readme.md"]);
        expect(result.unsupportedCount).toBe(2);
        expect(result.unsupportedNames).toEqual(["nexus-upload.sh", "make-bundle.sh"]);
        expect(result.oversizeNames).toEqual([]);
    });

    it("keeps hidden paths a silent drop but still counts oversize by name", () => {
        const result = filterFolderUploadFiles(
            [file("docs/.env"), file("docs/pic.png", 11 * 1024 * 1024), file("docs/a.md")],
            { allowedExtensions: allowed, maxSizeMB: 10 },
        );
        expect(result.valid.map((item) => item.name)).toEqual(["a.md"]);
        expect(result.unsupportedNames).toEqual([]);
        expect(result.oversizeNames).toEqual(["pic.png"]);
        expect(result.oversizeCount).toBe(1);
    });

    it("treats an extensionless file as unsupported", () => {
        const result = filterFolderUploadFiles([file("docs/Makefile")], {
            allowedExtensions: allowed,
            maxSizeMB: 10,
        });
        expect(result.valid).toEqual([]);
        expect(result.unsupportedNames).toEqual(["Makefile"]);
    });
});

describe("formatSkippedNames", () => {
    it("lists up to three names verbatim", () => {
        expect(formatSkippedNames(["a.sh"])).toBe("a.sh");
        expect(formatSkippedNames(["a.sh", "b.sh", "c.sh"])).toBe("a.sh, b.sh, c.sh");
    });

    it("collapses the tail into a count so the toast stays one line", () => {
        expect(formatSkippedNames(["a.sh", "b.sh", "c.sh", "d.sh", "e.sh"])).toBe("a.sh, b.sh, c.sh +2");
    });
});
