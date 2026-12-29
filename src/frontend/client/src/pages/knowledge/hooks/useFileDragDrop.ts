import { useRef, useCallback, useMemo } from "react";
import {
    MAX_UPLOAD_COUNT,
    DEFAULT_MAX_FILE_SIZE_MB,
    getAllowedMimeTypes,
    getAllowedExtensions,
    getMaxFileSizeBytesForFile,
    getMaxFileSizeMBForFile,
    type UploadSizeLimits,
} from "../knowledgeUtils";
import { extractDroppedDirectories, readFolderFilesRecursive } from "~/utils/folderUpload";
import { useLocalize } from "~/hooks";

// Only react to OS file-upload drags. Internal drags (e.g. F034 move, which
// carries "text/plain") must NOT trigger the upload overlay.
const isExternalFileDrag = (e: React.DragEvent) =>
    Array.from(e.dataTransfer?.types || []).includes("Files");

interface UseFileDragDropOptions {
    onDragStateChange?: (isDragging: boolean, error?: string | null) => void;
    onUploadFile: (files?: FileList | File[]) => void;
    /**
     * Folder drop handler. When provided, a dropped directory is read one level
     * deep (matching the folder-picker button) and handed off here. When omitted,
     * dropped folders are ignored.
     */
    onUploadFolder?: (
        files: File[],
        options: { allowedExtensions: readonly string[]; maxSizeMB: number; limits?: UploadSizeLimits },
    ) => void;
    /** Maximum single file size in MB (from env config). Falls back to DEFAULT_MAX_FILE_SIZE_MB. */
    maxFileSizeMB?: number;
    uploadSizeLimits?: UploadSizeLimits;
    /** Whether ETL4LM service is deployed; controls which extensions/MIME types are accepted. */
    enableEtl4lm?: boolean;
    mediaEnabled?: boolean;
    supportedExtensions?: readonly string[];
}

/**
 * Manages drag-and-drop file upload interactions.
 * Extracted from SpaceDetail/index.tsx.
 */
export function useFileDragDrop({
    onDragStateChange,
    onUploadFile,
    onUploadFolder,
    maxFileSizeMB,
    uploadSizeLimits,
    enableEtl4lm = false,
    mediaEnabled = false,
    supportedExtensions,
}: UseFileDragDropOptions) {
    const localize = useLocalize();
    const dragCounter = useRef(0);
    const limitMB = maxFileSizeMB ?? DEFAULT_MAX_FILE_SIZE_MB;
    const limits = useMemo(
        () => uploadSizeLimits ?? { defaultMaxMB: limitMB, mediaMaxMB: limitMB },
        [uploadSizeLimits, limitMB],
    );
    const allowedMime = useMemo(() => getAllowedMimeTypes(enableEtl4lm, mediaEnabled), [enableEtl4lm, mediaEnabled]);
    const allowedExt = useMemo(() => getAllowedExtensions(enableEtl4lm, mediaEnabled, supportedExtensions), [enableEtl4lm, mediaEnabled, supportedExtensions]);

    const validateDragItems = useCallback((items: DataTransferItemList): string | null => {
        if (items.length > MAX_UPLOAD_COUNT) return localize("com_knowledge.max_upload_count", { 0: MAX_UPLOAD_COUNT });

        for (let i = 0; i < items.length; i++) {
            const item = items[i];
            if (item.kind === "file") {
                const type = item.type.toLowerCase();
                if (type && !allowedMime.includes(type)) {
                    return `包含不支持的文件格式 (${type || localize("com_knowledge.unknown_format")})`;
                }
            }
        }
        return null;
    }, [allowedMime, localize]);

    const handleDragEnter = useCallback(
        (e: React.DragEvent) => {
            if (!isExternalFileDrag(e)) return;
            e.preventDefault();
            e.stopPropagation();
            dragCounter.current += 1;
            if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
                const error = validateDragItems(e.dataTransfer.items);
                onDragStateChange?.(true, error);
            }
        },
        [onDragStateChange, validateDragItems]
    );

    const handleDragLeave = useCallback(
        (e: React.DragEvent) => {
            if (!isExternalFileDrag(e)) return;
            e.preventDefault();
            e.stopPropagation();
            dragCounter.current -= 1;
            if (dragCounter.current === 0) {
                onDragStateChange?.(false);
            }
        },
        [onDragStateChange]
    );

    const handleDragOver = useCallback(
        (e: React.DragEvent) => {
            if (!isExternalFileDrag(e)) return;
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
                const error = validateDragItems(e.dataTransfer.items);
                onDragStateChange?.(true, error);
            }
        },
        [onDragStateChange, validateDragItems]
    );

    const handleDrop = useCallback(
        (e: React.DragEvent) => {
            if (!isExternalFileDrag(e)) return;
            e.preventDefault();
            e.stopPropagation();
            dragCounter.current = 0;

            // Folder drop: detect a dropped directory via the Entries API. The
            // entries must be read out synchronously here — the DataTransferItemList
            // is invalidated once this handler returns, though the FileSystemEntry
            // objects it yields stay valid for the async directory read.
            if (onUploadFolder) {
                const dirEntry = extractDroppedDirectories(e.dataTransfer)[0] ?? null;
                if (dirEntry) {
                    // handleUploadFolder owns count cap / hidden / dup-name / silent
                    // filtering, so read the whole tree (nested, F034 §5.5) and hand
                    // the files over. Any loose files in the same drop are ignored
                    // (button parity: one folder).
                    onDragStateChange?.(false);
                    void readFolderFilesRecursive(dirEntry, "").then((files) => {
                        if (files.length > 0) {
                            onUploadFolder(files, {
                                allowedExtensions: allowedExt,
                                maxSizeMB: limits.defaultMaxMB,
                                limits,
                            });
                        }
                    });
                    return;
                }
            }

            if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                const filesList = Array.from(e.dataTransfer.files);
                if (filesList.length > MAX_UPLOAD_COUNT) {
                    onDragStateChange?.(true, localize("com_knowledge.max_upload_count", { 0: MAX_UPLOAD_COUNT }));
                    onDragStateChange?.(false);
                    return;
                }

                for (const f of filesList) {
                    if (f.size > getMaxFileSizeBytesForFile(f.name, limits)) {
                        onDragStateChange?.(true, localize("com_knowledge.file_exceeds_limit", {
                            name: f.name,
                            size: getMaxFileSizeMBForFile(f.name, limits),
                        }));
                        setTimeout(() => onDragStateChange?.(false), 2000);
                        return;
                    }
                    const ext = f.name.split(".").pop()?.toLowerCase();
                    if (!ext || !allowedExt.includes(ext)) {
                        onDragStateChange?.(true, localize("com_knowledge.unsupported_file_format", { 0: f.name }));
                        onDragStateChange?.(false);
                        return;
                    }
                }

                onDragStateChange?.(false);
                onUploadFile(filesList);
            } else {
                onDragStateChange?.(false);
            }
        },
        [onDragStateChange, onUploadFile, onUploadFolder, limits, allowedExt, localize]
    );

    return {
        handleDragEnter,
        handleDragLeave,
        handleDragOver,
        handleDrop,
    };
}
