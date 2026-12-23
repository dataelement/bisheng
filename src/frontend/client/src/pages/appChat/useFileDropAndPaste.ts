// @ts-strict-ignore
import { useState, useRef, useEffect, useCallback } from 'react';
import { generateUUID } from '~/utils';
import { extractDroppedDirectories, readFolderFilesRecursive } from '~/utils/folderUpload';

// Clipboard screenshots always arrive as an image File named "image.png" (or
// with an empty name). InputFiles dedups by path + size + last-modified, so two
// different screenshots no longer collide, but they would still share a display
// name. Give generically-named pasted images a unique name so each paste can be
// addressed / previewed independently. Real named files (e.g. copied from
// Finder) keep their name.
const GENERIC_IMAGE_NAME = /^(image|screenshot|clipboard)?\.(png|jpe?g|gif|webp|bmp)$/i;
const uniquifyPastedFile = (file: File): File => {
    if (!file.type?.startsWith('image/')) return file;
    if (file.name && !GENERIC_IMAGE_NAME.test(file.name)) return file;
    const ext = (file.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
    const uniqueName = `image-${generateUUID(8)}.${ext}`;
    try {
        return new File([file], uniqueName, { type: file.type, lastModified: file.lastModified });
    } catch {
        return file;
    }
};

/**
 * @param allowFolders  Accept dropped DIRECTORIES, expanded recursively with the
 *   folder tree preserved on each File's `webkitRelativePath`. Task mode only:
 *   daily chat has no workspace to rebuild a tree in.
 */
export const useFileDropAndPaste = ({ enabled, onFilesReceived, allowFolders = false }) => {
    const [isDragging, setIsDragging] = useState(false);
    const dragCounter = useRef(0);

    // 1.  (full drag)
    useEffect(() => {
        if (!enabled) return;

        const handleDragEnter = (e) => {
            e.preventDefault();
            e.stopPropagation();
            dragCounter.current += 1;
            // vailte file type
            if (e.dataTransfer.items && e.dataTransfer.items.length > 0) {
                setIsDragging(true);
            }
        };

        const handleDragLeave = (e) => {
            e.preventDefault();
            e.stopPropagation();
            dragCounter.current -= 1;
            if (dragCounter.current === 0) {
                setIsDragging(false);
            }
        };

        const handleDragOver = (e) => {
            e.preventDefault();
            e.stopPropagation();
        };

        const handleDrop = (e) => {
            e.preventDefault();
            e.stopPropagation();
            setIsDragging(false);
            dragCounter.current = 0;

            // The skill upload dialog accepts .skill / .zip / .md. A drop there
            // must not also be treated as a chat attachment, which rejects .skill
            // and toasts that the application does not support the file type.
            const target = e.target;
            if (target instanceof Element && target.closest('[role="dialog"]')) return;

            // Directories must be pulled off the DataTransferItemList
            // synchronously — it is invalidated the moment this handler returns.
            // `dataTransfer.files` does not surface a dropped folder's contents at
            // all, so without this a dropped folder silently did nothing.
            const dirEntries = allowFolders ? extractDroppedDirectories(e.dataTransfer) : [];
            if (dirEntries.length > 0) {
                void Promise.all(dirEntries.map((dir) => readFolderFilesRecursive(dir, ''))).then((groups) => {
                    const files = groups.flat();
                    if (files.length > 0) onFilesReceived(files);
                });
                return;
            }

            if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                onFilesReceived(e.dataTransfer.files);
                e.dataTransfer.clearData();
            }
        };

        window.addEventListener('dragenter', handleDragEnter);
        window.addEventListener('dragleave', handleDragLeave);
        window.addEventListener('dragover', handleDragOver);
        window.addEventListener('drop', handleDrop);

        return () => {
            window.removeEventListener('dragenter', handleDragEnter);
            window.removeEventListener('dragleave', handleDragLeave);
            window.removeEventListener('dragover', handleDragOver);
            window.removeEventListener('drop', handleDrop);
        };
    }, [enabled, onFilesReceived, allowFolders]);

    // 2. pasete
    const handlePaste = useCallback((e) => {
        if (!enabled) return;

        const items = e.clipboardData?.items;
        const files = [];
        if (items) {
            for (let i = 0; i < items.length; i++) {
                if (items[i].kind === 'file') {
                    const file = items[i].getAsFile();
                    if (file) files.push(uniquifyPastedFile(file));
                }
            }
        }

        if (files.length > 0) {
            e.preventDefault(); // Prevent default paste behavior (to avoid pasting file names into the input box)
            onFilesReceived(files);
        }
    }, [enabled, onFilesReceived]);

    return {
        isDragging,
        handlePaste
    };
};