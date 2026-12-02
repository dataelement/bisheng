/**
 * A provider (WeKnora) space previews through a controlled content handle that
 * lives under `/api/v1`. Those URLs pass the browser-facing admission layer, and a
 * super admin's session is admitted only when the request names its management
 * tenant — a header the app's HTTP client adds and a viewer's bare `fetch(url)`
 * cannot. The page therefore reads the excerpt through the client and hands the
 * viewer a `blob:` URL. These tests pin that contract.
 */
import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { getFilePreviewApi } from "~/api/knowledge";
import request from "~/api/request";
import type { FilePreviewProps } from "./index";
import FilePreviewPage from "./FilePreviewPage";

jest.mock("~/api/knowledge", () => ({
    getFilePreviewApi: jest.fn(),
    getFileDownloadApi: jest.fn(),
}));
jest.mock("~/api/request", () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock("~/api/permission", () => ({ getMyResourcePermissions: jest.fn().mockResolvedValue({ actions: [] }) }));
jest.mock("~/hooks", () => ({
    useLocalize: () => (key: string) => key,
    useAuthContext: () => ({ user: { id: "7", role: "super_admin", tenant_id: 60 } }),
}));
jest.mock("~/pages/Subscription/AiChat/FileAiDock", () => ({ FileAiDock: () => null }));
jest.mock("./RichKnowledgePreview", () => ({ RichKnowledgePreview: () => null }));
jest.mock("./index", () => ({
    __esModule: true,
    default: ({ fileUrl, fileType }: FilePreviewProps) => (
        <section data-testid="preview" data-type={fileType} data-url={fileUrl} />
    ),
}));

const handle = "/api/v1/knowledge/space/18/files/57/content/preview?version_id=45&generation=1&epoch=1";
// File-content fixture, not UI copy: the viewer renders it verbatim.
const excerpt = "Parsed text excerpt (fixture)";
const originalFetch = global.fetch;

describe("provider text excerpt preview", () => {
    beforeEach(() => {
        __APP_ENV__.BASE_URL = "/workspace";
        window.matchMedia = jest.fn().mockReturnValue({
            matches: false, addEventListener: jest.fn(), removeEventListener: jest.fn(),
        });
        (URL as unknown as { createObjectURL: jest.Mock }).createObjectURL = jest.fn(() => "blob:excerpt");
        (URL as unknown as { revokeObjectURL: jest.Mock }).revokeObjectURL = jest.fn();
        jest.mocked(request.get).mockResolvedValue(new Blob([excerpt], { type: "text/plain" }) as never);
    });

    afterEach(() => {
        global.fetch = originalFetch;
        jest.clearAllMocks();
    });

    it("reads the handle through the app client and renders a blob URL", async () => {
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: "",
            preview_url: handle,
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/57?spaceId=18&name=emoji-cookbook.md"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(request.get).toHaveBeenCalledWith(handle, { responseType: "blob" }));
        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-url", "blob:excerpt"));
        // A markdown excerpt is markdown source: parse it, do not print it literally.
        expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "md");
    });

    it("renders a markdown original instead of the plain-text excerpt", async () => {
        const downloadHandle = "/api/v1/knowledge/space/18/files/57/content/download?version_id=45&generation=1&epoch=1";
        (URL as unknown as { createObjectURL: jest.Mock }).createObjectURL = jest.fn(() => "blob:markdown-original");
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: downloadHandle,
            preview_url: handle,
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/57?spaceId=18&name=emoji-cookbook.md"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        // The original bytes keep the real structure; the excerpt is a truncation.
        await waitFor(() => expect(request.get).toHaveBeenCalledWith(downloadHandle, { responseType: "blob" }));
        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "md"));
        expect(screen.getByTestId("preview")).toHaveAttribute("data-url", "blob:markdown-original");
        expect(request.get).toHaveBeenCalledTimes(1);
    });

    it("does not fall back to a raw cross-context fetch when the client read fails", async () => {
        jest.mocked(request.get).mockRejectedValue(new Error("400"));
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: "",
            preview_url: handle,
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        global.fetch = jest.fn();

        render(
            <MemoryRouter initialEntries={["/knowledge/file/57?spaceId=18&name=emoji-cookbook.md"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(request.get).toHaveBeenCalled());
        // The handle is never handed to the viewer: that is what produced the 400.
        expect(global.fetch).not.toHaveBeenCalledWith(expect.stringContaining("/content/preview"), expect.anything());
    });

    it("ignores a preview_url that is not this file's handle", async () => {
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: "",
            preview_url: "/api/v1/knowledge/space/18/files/58/content/preview?version_id=45&generation=1&epoch=1",
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/57?spaceId=18&name=emoji-cookbook.md"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(getFilePreviewApi).toHaveBeenCalledWith("18", "57"));
        expect(request.get).not.toHaveBeenCalled();
    });

    it("renders the original file for a locally renderable type", async () => {
        const downloadHandle = "/api/v1/knowledge/space/20/files/58/content/download?version_id=46&generation=1&epoch=1";
        (URL as unknown as { createObjectURL: jest.Mock }).createObjectURL = jest.fn(() => "blob:original");
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: downloadHandle,
            preview_url: "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1",
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/58?spaceId=20&name=bisheng.docx"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        // The real layout needs the original bytes, which are the download action.
        await waitFor(() => expect(request.get).toHaveBeenCalledWith(downloadHandle, { responseType: "blob" }));
        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "docx"));
        expect(screen.getByTestId("preview")).toHaveAttribute("data-url", "blob:original");
        expect(request.get).toHaveBeenCalledTimes(1);
    });

    it("falls back to the excerpt when the original cannot be read", async () => {
        const downloadHandle = "/api/v1/knowledge/space/20/files/58/content/download?version_id=46&generation=1&epoch=1";
        const excerptHandle = "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1";
        jest.mocked(request.get)
            .mockRejectedValueOnce(new Error("403"))
            .mockResolvedValueOnce(new Blob([excerpt], { type: "text/plain" }) as never);
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: downloadHandle,
            preview_url: excerptHandle,
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/58?spaceId=20&name=bisheng.docx"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "txt"));
        expect(request.get).toHaveBeenNthCalledWith(1, downloadHandle, { responseType: "blob" });
        expect(request.get).toHaveBeenNthCalledWith(2, excerptHandle, { responseType: "blob" });
    });

    it("keeps the excerpt when the reader has no download right", async () => {
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: "",
            preview_url: "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1",
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/58?spaceId=20&name=bisheng.docx"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "txt"));
        expect(request.get).toHaveBeenCalledTimes(1);
        expect(request.get).toHaveBeenCalledWith(
            "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1",
            { responseType: "blob" },
        );
    });

    it("renders the original from a deep link that carries no name", async () => {
        // The Wiki source list links with `?spaceId=` only; without the backend's
        // resolved name the page cannot tell a DOCX from an unknown file and fell
        // back to the parsed excerpt.
        const downloadHandle = "/api/v1/knowledge/space/20/files/58/content/download?version_id=46&generation=1&epoch=1";
        (URL as unknown as { createObjectURL: jest.Mock }).createObjectURL = jest.fn(() => "blob:original");
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: downloadHandle,
            preview_url: "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1",
            file_name: "bisheng.docx",
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/58?spaceId=20"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(request.get).toHaveBeenCalledWith(downloadHandle, { responseType: "blob" }));
        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "docx"));
        expect(screen.getByTestId("preview")).toHaveAttribute("data-url", "blob:original");
    });

    it("keeps the excerpt when a nameless deep link has no downloadable original", async () => {
        jest.mocked(getFilePreviewApi).mockResolvedValue({
            original_url: "",
            preview_url: "/api/v1/knowledge/space/20/files/58/content/preview?version_id=46&generation=1&epoch=1",
            file_name: "bisheng.docx",
            file_source: "space_upload",
            source_url: "", final_url: "", web_title: "", media_kind: "text_excerpt", html_preview_url: "",
        });
        render(
            <MemoryRouter initialEntries={["/knowledge/file/58?spaceId=20"]}>
                <Routes><Route path="/knowledge/file/:fileId" element={<FilePreviewPage />} /></Routes>
            </MemoryRouter>,
        );

        await waitFor(() => expect(screen.getByTestId("preview")).toHaveAttribute("data-type", "txt"));
        expect(request.get).toHaveBeenCalledTimes(1);
    });
});
