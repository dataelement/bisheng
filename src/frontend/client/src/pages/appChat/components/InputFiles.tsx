// @ts-strict-ignore

import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { isApiError } from "@bisheng/api-client";
import { Button } from "@bisheng/ui";
import { uploadChatFile } from "~/api/apps";
import { ImageReferenceStrip } from "~/components/Chat/attachments/ImageReferenceStrip";
import { completedAttachments, moveImage } from "~/components/Chat/attachments/imageReferences";
import { isChatImage, isFileNameAccepted } from "~/common/chatAccept";
import { MediaAttachmentChip } from "~/components/Chat/attachments/MediaAttachmentChip";
import { FileUploadThumbnail } from "~/components/Chat/attachments/UploadAttachmentThumbnail";
import { AttachmentIcon } from "~/components/svg";
import useLocalize from "~/hooks/useLocalize";
import { useToastContext } from "~/Providers";
import { cn, generateUUID } from "~/utils";
import {
    getMaxFileSizeBytesForFile,
    isHiddenPath,
    isMediaFileName,
    resolveUploadSizeLimits,
    type UploadSizeLimits,
} from "~/pages/knowledge/knowledgeUtils";
import { MAX_MEDIA_FILES } from "~/pages/appChat/fileAcceptUtils";
import {
    checkFolderBatch,
    FOLDER_INPUT_PROPS,
    getFileRelativePath,
    TASK_MODE_MAX_FOLDER_DEPTH,
    TASK_MODE_MAX_FOLDER_FILES,
} from "~/utils/folderUpload";
import {
    captureVideoPosterFromFile,
    getMediaKind,
    readMediaDurationFromFile,
    isMediaAttachmentFile,
} from "~/utils/mediaAttachmentUtils";

/** Isolated blob for XHR — avoids stalling when blob: preview URLs read the same File. */
function createUploadPayload(file: File): File | Blob {
    if (getMediaKind(file.name) === 'video') {
        return file.slice(0, file.size, file.type || undefined);
    }
    return file;
}

/** Unwrap BiSheng API envelope `{ status_code, data }` to the upload payload. */
const unwrapUploadPayload = (response: any) => {
    if (response?.status_code != null && response?.data != null) {
        return response.data;
    }
    if (response?.data?.filepath != null || response?.data?.file_path != null) {
        return response.data;
    }
    return response ?? {};
};

const logUploadStage = (fileName: string, stage: string, startedAt: number, extra?: Record<string, unknown>) => {
    const elapsedMs = Math.round(performance.now() - startedAt);
    console.info(`[client.media_upload] STAGE ${stage} elapsed_ms=${elapsedMs} file=${fileName}`, extra ?? '');
};

const checkFileType = (file, accepts) => {
    if (!accepts || accepts === '*') return true;
    // 后缀名匹配与「退出任务模式」的附件清理共用同一个匹配器
    if (isFileNameAccepted(file.name, accepts)) return true;
    // MIME type (例如 image/*)
    return accepts
        .split(',')
        .map(a => a.trim().toLowerCase())
        .some(type => !type.startsWith('.') && file.type.match(new RegExp(type.replace('*', '.*'))));
};

// @accepts '.png,.jpg'
// `hideTrigger` hides the built-in attachment icon; caller invokes
// `openPicker()` via the imperative ref (e.g. from the "+" menu).
const InputFiles = forwardRef(({ v, showVoice, accepts, disabled = false, size, uploadSizeLimits, onChange, onFilesStateChange, uploadMode, uploadFile, imageChoices = undefined, allowFolderUpload = false, hideTrigger = false, hideList = false }, ref) => {
    const t = useLocalize()
    const [files, setFiles] = useState([]);
    const filesRef = useRef([]);
    const remainingUploadsRef = useRef(0);
    const uploadQueueRef = useRef(Promise.resolve());
    // Attachments removed while their upload was still running. An in-flight
    // upload's progress/success callbacks close over a snapshot taken before the
    // removal, so without this they write the file straight back into the list
    // and the X button looks dead — the card stays, and stays even after the
    // upload finishes. Consulted by every upload callback before it touches state.
    const removedIdsRef = useRef<Set<string>>(new Set());
    // One controller per in-flight upload so removing an attachment also stops
    // the transfer instead of letting a 40MB body finish into a discarded slot.
    const uploadControllersRef = useRef<Map<string, AbortController>>(new Map());
    const { showToast } = useToastContext();

    const fileInputRef = useRef(null);
    // Second, directory-mode picker. `webkitdirectory` cannot be toggled on the
    // same input — the browser reads it once at click time — so the folder entry
    // gets its own hidden input.
    const folderInputRef = useRef(null);
    const resolvedLimits: UploadSizeLimits | null = uploadSizeLimits ?? null;
    const defaultFileSizeLimit = (size ?? 50) * 1024 * 1024;
    // Folder upload is task-mode only — daily chat has no agent workspace to
    // rebuild a directory tree in. It is NOT inferable from `uploadMode`: task
    // mode inside a conversation still uploads through the shared ('workstation')
    // endpoint and only becomes a task at submit time. The caller knows whether
    // task mode is on; this component does not.
    const supportsFolderUpload = !!allowFolderUpload;
    const notifyUploadedFiles = () => {
        const incomplete = imageChoices && (remainingUploadsRef.current > 0 ||
            filesRef.current.some(file => isChatImage(file.name) && file.uploadError));
        onChange(incomplete ? null : completedAttachments(filesRef.current));
    };

    const updateSelection = next => {
        filesRef.current = next;
        setFiles(next);
        onFilesStateChange?.(next);
        if (remainingUploadsRef.current === 0) notifyUploadedFiles();
    };

    const handleFileChange = (selectedFiles) => {
        const validFiles = [];
        const invalidFiles = [];
        const invalidTypeFiles = [];
        const duplicateFiles = [];

        if (fileInputRef.current) fileInputRef.current.value = '';
        if (folderInputRef.current) folderInputRef.current.value = '';
        // Block re-uploading a file already attached this round (filesRef stays in
        // sync with state) plus intra-batch dupes — the chat has no server-side
        // dedup. Scoped to the current turn since the list clears after send.
        //
        // Keyed by RELATIVE PATH, not by name: a folder upload routinely carries
        // several `summary.pdf` in different subdirectories, and a name-keyed set
        // silently dropped all but the first — data loss with no message.
        const seenPaths = new Set(filesRef.current.filter(file => !file.image).map((f) => f.relativePath || f.name));
        const existingMediaCount = filesRef.current.filter((f) => isMediaFileName(f.name)).length;
        let incomingMediaCount = 0;
        // Validate files based on file extensions
        selectedFiles.forEach((file) => {
            const relativePath = getFileRelativePath(file);
            if (!checkFileType(file, accepts)) {
                invalidTypeFiles.push(file);
                return;
            } else if (seenPaths.has(relativePath)) {
                duplicateFiles.push(file);
                return;
            }
            const maxBytes = resolvedLimits
                ? getMaxFileSizeBytesForFile(file.name, resolvedLimits)
                : defaultFileSizeLimit;
            if (isMediaFileName(file.name)) {
                incomingMediaCount += 1;
            }
            if (file.size <= maxBytes) {
                seenPaths.add(relativePath);
                validFiles.push({ id: generateUUID(6), file, relativePath });
            } else {
                // Carry the limit that actually rejected this file: media and
                // documents have different ceilings, and both are configurable.
                invalidFiles.push({ id: generateUUID(6), file, maxMB: Math.floor(maxBytes / 1024 / 1024) });
            }
        });

        if (existingMediaCount + incomingMediaCount > MAX_MEDIA_FILES) {
            showToast({ message: t('com_chat.media_file_too_many'), status: 'warning' });
            return;
        }

        if (invalidTypeFiles.length > 0) {
            showToast({ message: t('com_ui_upload_file_type_error'), status: 'warning' }); // 请确保你有对应多语言key或直接写死中文测试
        }
        // Notify about skipped duplicates
        if (duplicateFiles.length > 0) {
            showToast({ message: t('com_error_files_dupe'), status: 'info' });
        }
        // Show invalid file toast
        if (invalidFiles.length > 0) {
            invalidFiles.map(file =>
                showToast({
                    message: isMediaFileName(file.file.name)
                        // The ceiling comes from uploaded_media_maximum_size, so the
                        // message has to quote what was actually enforced — it read
                        // "1024M" to everyone, whatever the deployment allowed.
                        ? t('com_chat.media_file_too_large', { 0: file.maxMB })
                        : t('com_inputfiles_exceed_limit', { 0: file.file.name, 1: file.maxMB ?? size }),
                    status: 'info',
                })
            )
        }

        if (!validFiles.length) return;
        // A rejected reference would silently renumber all later images in the prompt.
        if (imageChoices && [...invalidTypeFiles, ...duplicateFiles, ...invalidFiles.map(item => item.file)]
            .some(file => isChatImage(file.name) || file.type?.startsWith('image/'))) return;

        // Trigger onChange with null to indicate uploading state
        onChange(null);

        // Add valid files to state with initial progress
        const filesWithProgress = validFiles.map(({ file, id, relativePath }) => {
            const isMedia = isMediaFileName(file.name);
            const isVideo = getMediaKind(file.name) === 'video';
            return {
                name: file.name,
                relativePath,
                size: file.size,
                type: file.type,
                isUploading: true,
                progress: 0,
                id,
                file,
                previewUrl: file.type?.startsWith('image/') || (imageChoices && isChatImage(file.name)) ? URL.createObjectURL(file) : undefined,
                // Video blob URLs during upload can block the XHR body on some browsers.
                mediaPreviewUrl: isMedia && !isVideo ? URL.createObjectURL(file) : undefined,
                mediaDurationSec: undefined,
            };
        });

        // filesRef mirrors the committed list, so the next list is derived from it
        // rather than inside a setFiles updater: an updater runs during render, and
        // notifying the parent from there updates it mid-render (React drops that
        // update — see the note below).
        const nextFiles = [...filesRef.current, ...filesWithProgress];
        filesRef.current = nextFiles;
        setFiles(nextFiles);
        onFilesStateChange?.(nextFiles);

        // Duration comes from the local file, so it is read as soon as the file
        // is picked rather than after the upload returns: it is what the hover
        // card shows while the upload is still running, and reading it here also
        // means an upload that fails still leaves a labelled card behind.
        // The state write and the parent notification are kept separate — doing
        // the latter inside a setFiles updater makes React update the parent
        // while this component is still rendering, and the update is dropped.
        filesWithProgress.forEach(({ file, id }: any) => {
            if (!file || !isMediaFileName(file.name)) {
                return;
            }
            readMediaDurationFromFile(file).then((mediaDurationSec) => {
                if (mediaDurationSec == null) {
                    return;
                }
                const updated = filesRef.current.map((f) =>
                    f.id === id ? { ...f, mediaDurationSec } : f,
                );
                filesRef.current = updated;
                setFiles(updated);
                onFilesStateChange?.(updated);
            });
        });

        // Local first-frame poster for video chips. The server cover only exists
        // after the turn is submitted and parsed, so without this the chip sits
        // as a bare icon for the whole time the user is composing. Best effort:
        // a codec the browser cannot decode just leaves the icon in place, and
        // the server poster replaces this blob as soon as it lands.
        filesWithProgress.forEach(({ file, id }: { file: File; id: string }) => {
            if (!file || getMediaKind(file.name) !== 'video') {
                return;
            }
            captureVideoPosterFromFile(file).then((mediaCoverUrl) => {
                if (!mediaCoverUrl) {
                    return;
                }
                const target = filesRef.current.find((f) => f.id === id);
                // Removed while decoding, or the server poster won the race.
                if (!target || target.cover_filepath) {
                    URL.revokeObjectURL(mediaCoverUrl);
                    return;
                }
                const updated = filesRef.current.map((f) =>
                    f.id === id ? { ...f, mediaCoverUrl } : f,
                );
                filesRef.current = updated;
                setFiles(updated);
                onFilesStateChange?.(updated);
            });
        });

        uploadFiles(validFiles);
    };

    const uploadFiles = (validFiles: { file: File; id: string }[]) => {
        // Keep track of the number of remaining uploads across concurrent batches.
        remainingUploadsRef.current += validFiles.length;

        const uploadOne = async ({ file, id }: { file: File; id: string }) => {
            if (uploadFile && !filesRef.current.some(item => item.id === id)) {
                removedIdsRef.current.delete(id);
                return;
            }
            const uploadStartedAt = performance.now();
            const uploadPayload = createUploadPayload(file);
            logUploadStage(file.name, 'queue', uploadStartedAt, { size: file.size, type: file.type });
            let lastLoggedProgress = -1;
            const controller = new AbortController();
            uploadControllersRef.current.set(id, controller);
            const onProgress = (progress) => {
                if (progress >= 100 && lastLoggedProgress < 100) {
                    logUploadStage(file.name, 'xhr_upload_complete', uploadStartedAt, { progress });
                    lastLoggedProgress = 100;
                } else if (progress - lastLoggedProgress >= 25) {
                    logUploadStage(file.name, 'xhr_progress', uploadStartedAt, { progress });
                    lastLoggedProgress = progress;
                }
                // The user removed this attachment while it was uploading; writing
                // progress back would resurrect the card they just dismissed.
                if (removedIdsRef.current.has(id)) {
                    return;
                }
                // Update progress for each file individually. Derived from filesRef
                // (not a setFiles updater) so the parent notification below happens
                // outside render — see the note in the selection handler.
                const updatedFiles = filesRef.current.map(f => (
                    f.id === id ? { ...f, progress } : f
                ));
                filesRef.current = updatedFiles;
                setFiles(updatedFiles);
                onFilesStateChange?.(updatedFiles);
            };
            return (uploadFile ? uploadFile(file, controller.signal) : uploadChatFile(v, uploadPayload, onProgress, uploadMode, file.name, controller.signal)).then(response => {
                if (removedIdsRef.current.has(id)) {
                    // Removed mid-flight: the upload landed, but the attachment is
                    // gone from the user's list and must not come back.
                    logUploadStage(file.name, 'discarded_after_remove', uploadStartedAt);
                    return;
                }
                logUploadStage(file.name, 'api_response', uploadStartedAt, {
                    status_code: response?.status_code,
                });
                if (response?.status_code != null && response.status_code !== 200) {
                    throw new Error(response.status_message || 'upload failed');
                }
                const responseData = unwrapUploadPayload(response);
                // Upload API returns `filepath` (no underscore). Keep `file_path` fallback
                // for any caller/endpoint that still uses the snake-case form.
                const filePath = responseData.filepath ?? responseData.file_path;
                if (!filePath) {
                    throw new Error('upload response missing filepath');
                }
                logUploadStage(file.name, 'parsed_filepath', uploadStartedAt);
                const fileId = responseData.file_id; // Server-returned file_id
                const coverFilepath = responseData.cover_filepath;
                const parsingStatus = responseData.parsing_status ?? 'completed';
                filesRef.current = filesRef.current.map(f => {
                    if (f.id === id) {
                        const next = {
                            ...f,
                            isUploading: false,
                            filePath,
                            fileId,
                            context_id: responseData.context_id,
                            content_hash: responseData.content_hash,
                            warning: responseData.warning,
                            parsingStatus,
                            progress: 100,
                            ...(coverFilepath ? { cover_filepath: coverFilepath } : {}),
                        };
                        if (coverFilepath && f.mediaCoverUrl?.startsWith('blob:')) {
                            URL.revokeObjectURL(f.mediaCoverUrl);
                            next.mediaCoverUrl = undefined;
                        }
                        return next;
                    }
                    return f;
                });
                setFiles(filesRef.current);
                onFilesStateChange?.(filesRef.current);

                // Duration is read when the file is picked, not here — see the
                // selection handler above.

                remainingUploadsRef.current -= 1; // Decrease the remaining uploads count
                if (!uploadFile || remainingUploadsRef.current === 0) notifyUploadedFiles();
                logUploadStage(file.name, 'state_committed', uploadStartedAt);
            }).catch((e) => {
                if (removedIdsRef.current.has(id)) {
                    // The abort below is the user's own removal, not a failure:
                    // the card is already gone and the counter already decremented,
                    // so an error toast here would be a lie and a second
                    // handleFileRemove would decrement twice.
                    logUploadStage(file.name, 'aborted_by_remove', uploadStartedAt);
                    return;
                }
                logUploadStage(file.name, 'failed', uploadStartedAt);
                const fallback = t('com_inputfiles_upload_failed', { 0: file.name });
                if (uploadFile || (imageChoices && isChatImage(file.name))) {
                    const reason = isApiError(e)
                        ? e.httpStatus === 413 ? t('api_errors.assistantAttachmentTooLarge') : e.message
                        : fallback;
                    const next = filesRef.current.map(item => item.id === id
                        ? { ...item, isUploading: false, uploadError: reason }
                        : item);
                    filesRef.current = next;
                    setFiles(next);
                    onFilesStateChange?.(next);
                    remainingUploadsRef.current -= 1;
                    if (remainingUploadsRef.current === 0) notifyUploadedFiles();
                    return;
                }
                showToast({ message: fallback, status: 'warning' });
                handleFileRemove(id);
                notifyUploadedFiles();
            }).finally(() => {
                uploadControllersRef.current.delete(id);
                removedIdsRef.current.delete(id);
            });
        };

        // The assistant workspace allows one writer, including across selections.
        if (uploadFile) {
            for (const item of validFiles) {
                uploadQueueRef.current = uploadQueueRef.current.then(() => uploadOne(item));
            }
            return;
        }

        // Video uploads are serialized so the XHR body is not starved by parallel work.
        const hasVideo = validFiles.some(({ file }) => getMediaKind(file.name) === 'video');
        const uploadTask = hasVideo
            ? validFiles.reduce(
                (chain, item) => chain.then(() => uploadOne(item)),
                Promise.resolve(),
            )
            : Promise.all(validFiles.map((item) => uploadOne(item)));

        uploadTask.then(() => {
            notifyUploadedFiles();
        });
    };

    /**
     * Folder pick / drop.
     *
     * Filters BEFORE gating, deliberately: every macOS folder carries `.DS_Store`
     * and a real one carries files the platform cannot parse. Counting those
     * toward the 100-file cap would reject folders that were never going to
     * upload them — the cap exists to bound what actually reaches the workspace.
     * What survives goes through the normal upload path, where per-file size,
     * dedupe, upload and chips already work off `relativePath`.
     */
    const handleFolderChange = (selectedFiles: File[]) => {
        if (folderInputRef.current) folderInputRef.current.value = '';
        if (!selectedFiles.length) return;

        // Hidden files and anything inside a hidden directory (.git/, .venv/…) are
        // a silent drop: nobody means to attach them, so saying so is just noise.
        const visible = selectedFiles.filter((file) => !isHiddenPath(getFileRelativePath(file)));
        const supported = visible.filter((file) => checkFileType(file, accepts));
        const skipped = visible.length - supported.length;

        if (!supported.length) {
            showToast({ message: t('com_ui_upload_file_type_error'), status: 'warning' });
            return;
        }
        if (skipped > 0) {
            showToast({ message: t('com_folder_upload_skipped_unsupported', { 0: skipped }), status: 'info' });
        }

        const { rejection } = checkFolderBatch(supported);
        if (rejection) {
            const message = rejection === 'count'
                ? t('com_folder_upload_too_many', { 0: TASK_MODE_MAX_FOLDER_FILES })
                : rejection === 'size'
                    ? t('com_folder_upload_too_large')
                    : t('com_folder_upload_too_deep', { 0: TASK_MODE_MAX_FOLDER_DEPTH });
            showToast({ message, status: 'warning' });
            return;
        }
        handleFileChange(supported);
    };

    useImperativeHandle(ref, () => ({
        upload: (fileList) => {
            if (disabled) return;
            const files = Array.from(fileList) as File[];
            // A drop can carry a whole directory; route it through the gate.
            if (supportsFolderUpload && files.some((f) => getFileRelativePath(f) !== f.name)) {
                handleFolderChange(files);
                return;
            }
            handleFileChange(files);
        },
        removeByClientId: (clientId) => {
            handleFileRemove(clientId);
        },
        openPicker: () => {
            if (disabled) return;
            fileInputRef.current?.click();
        },
        openFolderPicker: () => {
            if (disabled || !supportsFolderUpload) return;
            folderInputRef.current?.click();
        },
        supportsFolderUpload,
        clear: () => {
            filesRef.current.forEach(f => {
                if (f.previewUrl?.startsWith('blob:')) URL.revokeObjectURL(f.previewUrl);
                if (f.mediaPreviewUrl) URL.revokeObjectURL(f.mediaPreviewUrl);
                if (f.mediaCoverUrl?.startsWith('blob:')) URL.revokeObjectURL(f.mediaCoverUrl);
            });
            setFiles([]);
            filesRef.current = [];
            onFilesStateChange?.([]);
            onChange([]);
        }
    }));

    // Release any live object URLs when the component unmounts so pinned image
    // previews don't leak blobs.
    useEffect(() => () => {
        for (const [id, controller] of uploadControllersRef.current) {
            removedIdsRef.current.add(id);
            controller.abort();
        }
        filesRef.current.forEach(f => {
            if (f.previewUrl?.startsWith('blob:')) URL.revokeObjectURL(f.previewUrl);
            if (f.mediaPreviewUrl) URL.revokeObjectURL(f.mediaPreviewUrl);
            if (f.mediaCoverUrl?.startsWith('blob:')) URL.revokeObjectURL(f.mediaCoverUrl);
        });
        filesRef.current = [];
    }, []);

    // Keyed by the per-attachment client id, not by name. Two files from
    // different folders can share a name, and removing "the one called
    // summary.pdf" would then take both out.
    const handleFileRemove = (clientId) => {
        const removed = filesRef.current.find(file => String(file.id) === String(clientId));
        // Claim the id BEFORE touching state: an upload still in flight has
        // callbacks queued that would otherwise write this attachment straight
        // back in, which is what made the X button look dead mid-upload.
        if (removed?.isUploading) {
            removedIdsRef.current.add(String(clientId));
            uploadControllersRef.current.get(String(clientId))?.abort();
        }
        if (removed?.previewUrl?.startsWith('blob:')) URL.revokeObjectURL(removed.previewUrl);
        if (removed?.mediaPreviewUrl) URL.revokeObjectURL(removed.mediaPreviewUrl);
        if (removed?.mediaCoverUrl?.startsWith('blob:')) URL.revokeObjectURL(removed.mediaCoverUrl);
        const res = filesRef.current.filter(file => String(file.id) !== String(clientId));
        if (removed?.isUploading) remainingUploadsRef.current = Math.max(remainingUploadsRef.current - 1, 0);
        updateSelection(res);
    };

    const renderInlineFileChip = (file, index) => {
        const isMedia = isMediaAttachmentFile({ name: file.name });

        if (file.uploadError) return (
            <div key={file.id} className="flex w-44 shrink-0 flex-col gap-1 rounded-md border border-border p-2 text-sm">
                <span className="truncate" title={file.name}>{file.name}</span>
                <span className="text-destructive">{file.uploadError}</span>
                <div className="flex gap-1">
                    <Button size="small" variant="text" disabled={disabled} onClick={() => {
                        // Retry in place. Removing and re-adding would expose an incomplete
                        // selection and move this image behind the other references.
                        onChange(null);
                        const id = generateUUID(6);
                        const next = filesRef.current.map(item => item.id === file.id
                            ? { ...item, id, progress: 0, uploadError: undefined, isUploading: true }
                            : item);
                        filesRef.current = next;
                        setFiles(next);
                        onFilesStateChange?.(next);
                        uploadFiles([{ id, file: file.file }]);
                    }}>{t('com_ui_retry')}</Button>
                    <Button size="small" variant="text" onClick={() => handleFileRemove(file.id)}>{t('com_ui_delete')}</Button>
                </div>
            </div>
        );

        if (isMedia) {
            return (
                <MediaAttachmentChip
                    key={file.id || index}
                    file={{
                        name: file.name,
                        filepath: file.filePath,
                        cover_filepath: file.cover_filepath,
                        isUploading: file.isUploading,
                        mediaPreviewUrl: file.mediaPreviewUrl,
                        mediaCoverUrl: file.mediaCoverUrl,
                        mediaDurationSec: file.mediaDurationSec,
                    }}
                    onRemove={() => handleFileRemove(file.id)}
                    variant="bar"
                />
            );
        }

        return (
            <FileUploadThumbnail
                key={file.id || index}
                fileName={file.name}
                previewUrl={/\.(png|jpe?g|bmp|gif|webp)$/i.test(file.name) ? file.previewUrl : undefined}
                variant="bar"
                isUploading={file.isUploading}
                onRemove={() => handleFileRemove(file.id)}
            />
        );
    };

    const inline = imageChoices ? files.filter(file => file.uploadError ||
        (!hideList && (file.isUploading || !isChatImage(file.name)))) : hideList ? [] : files;
    return (
        <div className={imageChoices ? "w-full min-w-0" : undefined} hidden={hideTrigger && hideList && !imageChoices}>
            {imageChoices && <ImageReferenceStrip files={files} choices={imageChoices}
                disabled={disabled || files.some(file => file.isUploading)}
                onAdd={file => {
                    if (!filesRef.current.some(item => item.id === file.id)) updateSelection([...filesRef.current, file]);
                }}
                onRemove={handleFileRemove}
                onMove={(id, offset) => updateSelection(moveImage(filesRef.current, id, offset))} />}
            {/* Displaying files */}
            {!!inline.length && (
                <div className="flex max-w-full gap-2 overflow-x-auto overflow-y-hidden p-2 pb-3">
                    {inline.map(renderInlineFileChip)}
                </div>
            )}

            {/* File Upload Button — hidden when invoked from the "+" menu. */}
            {!hideTrigger && (
                <div
                    className={cn(
                        'absolute z-10 bottom-3 cursor-pointer p-1 hover:bg-gray-200 rounded-full',
                        showVoice ? 'right-[92px]' : 'right-14',
                        disabled ? 'pointer-events-none opacity-40' : ''
                    )}
                    onClick={() => !disabled && fileInputRef.current.click()}
                >
                    <AttachmentIcon />
                </div>
            )}

            {/* File Input */}
            <input
                type="file"
                ref={fileInputRef}
                multiple
                accept={accepts}
                onChange={(e) => handleFileChange(Array.from(e.target.files))}
                className="hidden"
            />

            {/* Directory Input — task mode only; opened via openFolderPicker().
                `accept` is deliberately omitted: a folder legitimately contains
                unsupported files, and they are filtered per-file downstream
                instead of making the picker itself look broken. */}
            {supportsFolderUpload && (
                <input
                    type="file"
                    ref={folderInputRef}
                    multiple
                    {...FOLDER_INPUT_PROPS}
                    onChange={(e) => handleFolderChange(Array.from(e.target.files))}
                    className="hidden"
                />
            )}
        </div>
    );
});

export default InputFiles;
