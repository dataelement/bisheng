/**
 * Provider (WeKnora) downloads must go through the app HTTP client.
 *
 * A provider content handle lives under `/api/v1`, so it passes the browser-facing
 * admission layer. A super admin's session is admitted only when the request names
 * its management tenant (`19703` → HTTP 400 otherwise), and that header is added by
 * the client interceptor — a bare `<a href>` navigation cannot send it. The list
 * row download used exactly that navigation, so every provider file download
 * opened a blank 400 page. Native spaces were unaffected: their URLs are signed
 * object-storage paths under /bisheng or /tmp-dir.
 */
import { downloadKnowledgeUrl, isProviderContentUrl } from "./knowledgeUtils";

const handle = "/api/v1/knowledge/space/20/files/58/content/download?version_id=46&generation=1&epoch=1";
const mockRequestGet = jest.fn();

jest.mock("~/api/request", () => ({
    __esModule: true,
    default: { get: (...args: unknown[]) => mockRequestGet(...args) },
}));

function anchorClicks(): { hrefs: string[]; restore: () => void } {
    const hrefs: string[] = [];
    const realCreate = document.createElement.bind(document);
    const spy = jest.spyOn(document, "createElement").mockImplementation((tag: string) => {
        const element = realCreate(tag);
        if (tag === "a") {
            const click = element.click.bind(element);
            element.click = () => {
                hrefs.push((element as HTMLAnchorElement).getAttribute("href") ?? "");
                click();
            };
        }
        return element;
    });
    return { hrefs, restore: () => spy.mockRestore() };
}

describe("isProviderContentUrl", () => {
    it.each([
        [handle, true],
        ["/api/v1/knowledge/space/20/files/58/content/preview?version_id=46", true],
        ["/bisheng/preview/58.docx?X-Amz-Signature=abc", false],
        ["/tmp-dir/58.docx", false],
        ["/api/v1/knowledge/space/20/files/58/preview", false],
        ["/api/v1/knowledge/space/20/files/58/content/downloader", false],
    ])("%s → %s", (url, expected) => {
        expect(isProviderContentUrl(url)).toBe(expected);
    });
});

describe("downloadKnowledgeUrl", () => {
    beforeEach(() => {
        mockRequestGet.mockReset();
        (URL as unknown as { createObjectURL: jest.Mock }).createObjectURL = jest.fn(() => "blob:file");
        (URL as unknown as { revokeObjectURL: jest.Mock }).revokeObjectURL = jest.fn();
    });

    it("reads a provider handle through the client and saves the blob", async () => {
        mockRequestGet.mockResolvedValue(new Blob([new Uint8Array([1, 2, 3])]));
        const clicks = anchorClicks();
        try {
            await expect(downloadKnowledgeUrl(handle, "bisheng.docx")).resolves.toBe(true);
        } finally {
            clicks.restore();
        }
        expect(mockRequestGet).toHaveBeenCalledWith(handle, { responseType: "blob" });
        expect(clicks.hrefs).toEqual(["blob:file"]);
        expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:file");
    });

    it("reports failure instead of navigating when the client read fails", async () => {
        mockRequestGet.mockRejectedValue(new Error("400"));
        const clicks = anchorClicks();
        let result: boolean;
        try {
            result = await downloadKnowledgeUrl(handle, "bisheng.docx");
        } finally {
            clicks.restore();
        }
        expect(result).toBe(false);
        // No navigation to an API handle: that is what produced the blank 400 tab.
        expect(clicks.hrefs).toEqual([]);
    });

    it("navigates directly for object-storage URLs", async () => {
        const clicks = anchorClicks();
        try {
            await expect(
                downloadKnowledgeUrl("/bisheng/preview/58.docx?X-Amz-Signature=abc", "58.docx"),
            ).resolves.toBe(true);
        } finally {
            clicks.restore();
        }
        expect(mockRequestGet).not.toHaveBeenCalled();
        expect(clicks.hrefs).toEqual(["/bisheng/preview/58.docx?X-Amz-Signature=abc"]);
    });
});
