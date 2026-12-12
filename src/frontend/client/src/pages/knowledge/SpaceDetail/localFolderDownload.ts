import { openDownloadStream, type DownloadManifestEntry } from "~/api/knowledgeDownloads";

type PickerWindow = Window & {
    showDirectoryPicker?: (options: { mode: "readwrite" }) => Promise<FileSystemDirectoryHandle>;
};

const disallowedPathCharacters = /[<>:"/\\|?*]/;
const reservedDeviceName = /^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)/i;

function validatePath(path: string[]) {
    if (!path.length || path.some((segment) =>
        !segment
        || segment.endsWith(".")
        || segment.endsWith(" ")
        || disallowedPathCharacters.test(segment)
        || reservedDeviceName.test(segment)
        || Array.from(segment).some((character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127)
    )) {
        throw new Error("Unsafe download path");
    }
}

export function supportsFolderDownload(isMobile: boolean) {
    return !isMobile && window.isSecureContext
        && typeof (window as PickerWindow).showDirectoryPicker === "function"
        && typeof FileSystemFileHandle !== "undefined"
        && typeof FileSystemFileHandle.prototype.createWritable === "function"
        && typeof ReadableStream.prototype.pipeTo === "function";
}

export function chooseDownloadFolder() {
    const picker = (window as PickerWindow).showDirectoryPicker;
    if (!picker) {
        throw new Error("Folder picker unavailable");
    }
    return picker.call(window, { mode: "readwrite" });
}

function isMissingFile(error: unknown) {
    return error instanceof DOMException && error.name === "NotFoundError";
}

async function ensureFileAbsent(directory: FileSystemDirectoryHandle, name: string) {
    try {
        await directory.getFileHandle(name);
    } catch (error) {
        if (isMissingFile(error)) {
            return;
        }
        throw error;
    }
    throw new Error("Local file already exists");
}

async function getDirectory(directory: FileSystemDirectoryHandle, path: string[], signal: AbortSignal) {
    let current = directory;
    for (const segment of path) {
        signal.throwIfAborted();
        current = await current.getDirectoryHandle(segment, { create: true });
    }
    return current;
}

async function removeUnwrittenFile(
    directory: FileSystemDirectoryHandle,
    name: string,
    created: FileSystemFileHandle,
    initial: File,
) {
    const current = await directory.getFileHandle(name);
    const currentFile = await current.getFile();
    if (currentFile.size === 0 && currentFile.lastModified === initial.lastModified
        && await current.isSameEntry(created)) {
        await directory.removeEntry(name);
    }
}

async function saveFile(
    directory: FileSystemDirectoryHandle,
    name: string,
    getStream: () => Promise<ReadableStream<Uint8Array>>,
    signal: AbortSignal,
) {
    await ensureFileAbsent(directory, name);
    const source = await getStream();
    let file: FileSystemFileHandle | undefined;
    let initial: File | undefined;
    let writer: FileSystemWritableFileStream | undefined;
    try {
        signal.throwIfAborted();
        await ensureFileAbsent(directory, name);
        file = await directory.getFileHandle(name, { create: true });
        initial = await file.getFile();
        if (initial.size !== 0) {
            throw new Error("Local file already exists");
        }
        const options = { keepExistingData: false, mode: "exclusive" } as const;
        writer = await file.createWritable(options);
        await source.pipeTo(writer, { signal, preventClose: true });
        signal.throwIfAborted();
        const current = await directory.getFileHandle(name);
        const content = await current.getFile();
        if (content.size !== 0 || content.lastModified !== initial.lastModified || !await current.isSameEntry(file)) {
            throw new Error("Local file changed during download");
        }
        await writer.close();
    } catch (error) {
        await source.cancel().catch(() => undefined);
        await writer?.abort().catch(() => undefined);
        if (file && initial?.size === 0) {
            await removeUnwrittenFile(directory, name, file, initial).catch(() => undefined);
        }
        throw error;
    }
}

export async function saveManifestEntry(
    root: FileSystemDirectoryHandle,
    spaceId: string,
    entry: DownloadManifestEntry,
    signal: AbortSignal,
) {
    validatePath(entry.path);
    signal.throwIfAborted();
    if (entry.file_id === null) {
        await getDirectory(root, entry.path, signal);
        return;
    }
    const { file_id: fileId, revision, path } = entry;
    if (!revision) {
        throw new Error("Download revision missing");
    }
    const directory = await getDirectory(root, path.slice(0, -1), signal);
    const name = path[path.length - 1];
    const save = () => saveFile(directory, name, () => openDownloadStream(spaceId, fileId, revision, signal), signal);
    if (navigator.locks) {
        await navigator.locks.request("knowledge-folder-download", { signal }, save);
    } else {
        await save();
    }
}
