import { useEffect, useRef, useState } from "react";

import {
    getDownloadArchive,
    getDownloadManifestPage,
    KnowledgeDownloadPermissionError,
    type DownloadManifestEntry,
    type DownloadSelection,
} from "~/api/knowledgeDownloads";
import { useLocalize } from "~/hooks";
import { useToastContext } from "~/Providers";
import { triggerUrlDownload } from "../knowledgeUtils";
import { resolveDownloadErrorMessage } from "./downloadErrorMessage";
import { chooseDownloadFolder, saveManifestEntry, supportsFolderDownload } from "./localFolderDownload";

interface DownloadCounts {
    saved: number;
    folders: number;
    skipped: number;
    failed: number;
}

export interface FolderDownloadResult extends DownloadCounts {
    spaceId: string;
    phase: "zip_fallback" | "done" | "empty" | "error";
    canRetry: boolean;
    error?: unknown;
}

interface DownloadSession {
    spaceId: string;
    selection: DownloadSelection;
    archiveName?: string;
    controller: AbortController;
    directory?: FileSystemDirectoryHandle;
    running: boolean;
    failures: DownloadManifestEntry[];
}

const emptyCounts = (): DownloadCounts => ({ saved: 0, folders: 0, skipped: 0, failed: 0 });

export function useFolderDownload(spaceId: string, isMobile: boolean) {
    const active = useRef<DownloadSession | null>(null);
    const [result, setResult] = useState<FolderDownloadResult | null>(null);
    const localize = useLocalize();
    const { showToast } = useToastContext();

    useEffect(() => () => {
        if (active.current?.spaceId === spaceId) {
            active.current.controller.abort();
            active.current = null;
        }
    }, [spaceId]);

    function publish(session: DownloadSession, outcome: Omit<FolderDownloadResult, "spaceId">) {
        if (active.current === session && !session.controller.signal.aborted) {
            setResult({ ...outcome, spaceId: session.spaceId });
        }
    }

    function run(session: DownloadSession, download: () => Promise<void>) {
        if (session.running) return;
        session.running = true;
        setResult(null);
        void download().finally(() => { session.running = false; });
    }

    async function writeEntries(
        session: DownloadSession,
        directory: FileSystemDirectoryHandle,
        entries: DownloadManifestEntry[],
        counts: DownloadCounts,
    ) {
        const signal = session.controller.signal;
        session.failures = [];

        for (const entry of entries) {
            if (signal.aborted) break;
            try {
                await saveManifestEntry(directory, session.spaceId, entry, signal);
                if (entry.file_id === null) {
                    counts.folders++;
                } else {
                    counts.saved++;
                }
            } catch (error) {
                if (signal.aborted) break;
                if (error instanceof KnowledgeDownloadPermissionError) {
                    counts.skipped++;
                } else {
                    session.failures.push(entry);
                    counts.failed++;
                }
            }
        }

        if (signal.aborted || active.current !== session) return;
        if (counts.failed === 0 && counts.skipped === 0) {
            active.current = null;
            showToast({ message: localize("com_knowledge.folder_download.success"), status: "success" });
            return;
        }

        publish(session, { ...counts, phase: "done", canRetry: session.failures.length > 0 });
    }

    async function prepare(session: DownloadSession, directory: FileSystemDirectoryHandle) {
        const counts = emptyCounts();
        const signal = session.controller.signal;
        try {
            const entries: DownloadManifestEntry[] = [];
            let cursor: string | null = null;
            do {
                const page = await getDownloadManifestPage(session.spaceId, session.selection, cursor, signal);
                entries.push(...page.entries);
                counts.skipped += page.skipped;
                counts.failed += page.failed;
                cursor = page.next_cursor;
            } while (cursor && !signal.aborted);

            if (signal.aborted) return;
            if (!entries.length) {
                publish(session, { ...counts, phase: "empty", canRetry: false });
                return;
            }
            await writeEntries(session, directory, entries, counts);
        } catch (error) {
            publish(session, { ...counts, phase: "error", canRetry: true, error });
        }
    }

    async function pick(session: DownloadSession) {
        try {
            const directory = await chooseDownloadFolder();
            if (session.controller.signal.aborted || session !== active.current) {
                return;
            }
            session.directory = directory;
            await prepare(session, directory);
        } catch (error) {
            if (active.current !== session) return;
            if (error instanceof DOMException && error.name === "AbortError") {
                close();
                return;
            }
            publish(session, { ...emptyCounts(), phase: "zip_fallback", canRetry: false });
        }
    }

    async function downloadZip(session: DownloadSession) {
        try {
            const result = await getDownloadArchive(session.spaceId, session.selection, session.controller.signal);
            if (active.current !== session || session.controller.signal.aborted) return;
            const skipped = result.skipped ?? 0;
            const failed = result.failed ?? 0;
            if (result.url) {
                const archiveName = result.url.split("?")[0].split("/").pop();
                triggerUrlDownload(result.url, session.archiveName ?? archiveName);
                showToast({
                    message: localize("com_knowledge.folder_download.zip_started", { skipped, failed }),
                    status: "success",
                });
            } else {
                showToast({
                    message: localize("com_knowledge.folder_download.zip_empty", { skipped, failed }),
                    status: "warning",
                });
            }
        } catch (error) {
            if (!session.controller.signal.aborted) {
                showToast({
                    message: resolveDownloadErrorMessage(error, localize("com_knowledge.download_failed")),
                    status: "warning",
                });
            }
        } finally {
            if (active.current === session) {
                active.current = null;
            }
        }
    }

    function start(selection: DownloadSelection, archiveName?: string) {
        if (active.current) return;
        const session: DownloadSession = {
            spaceId, selection, archiveName, controller: new AbortController(), running: false, failures: [],
        };
        active.current = session;
        if (supportsFolderDownload(isMobile)) {
            run(session, () => pick(session));
        } else {
            run(session, () => downloadZip(session));
        }
    }

    function useZip() {
        const session = active.current;
        if (session) run(session, () => downloadZip(session));
    }

    function retry() {
        const session = active.current;
        const directory = session?.directory;
        if (!session || !directory || !result?.canRetry) return;
        if (result.phase === "error") {
            run(session, () => prepare(session, directory));
        } else {
            const { saved, folders, skipped, failed } = result;
            run(session, () => writeEntries(session, directory, session.failures, {
                saved, folders, skipped, failed: failed - session.failures.length,
            }));
        }
    }

    function close() {
        active.current?.controller.abort();
        active.current = null;
        setResult(null);
    }

    return {
        result: result?.spaceId === spaceId ? result : null,
        start,
        useZip,
        retry,
        close,
    };
}
