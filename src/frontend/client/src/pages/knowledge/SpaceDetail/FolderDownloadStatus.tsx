import { Button } from "~/components/ui/Button";
import { useLocalize } from "~/hooks";
import { resolveDownloadErrorMessage } from "./downloadErrorMessage";
import type { FolderDownloadResult } from "./useFolderDownload";

interface FolderDownloadStatusProps {
    result: FolderDownloadResult | null;
    onChooseAgain: () => void;
    onUseZip: () => void;
    onRetry: () => void;
    onClose: () => void;
}

export function FolderDownloadStatus({
    result, onChooseAgain, onUseZip, onRetry, onClose,
}: FolderDownloadStatusProps) {
    const localize = useLocalize();
    if (!result) return null;

    const { phase, saved, folders, skipped, failed, error, canRetry } = result;
    const descriptions = {
        choose_again: localize("com_knowledge.folder_download.choose_again_hint"),
        done: localize("com_knowledge.folder_download.saved", { count: saved }),
        empty: localize("com_knowledge.folder_download.empty"),
        error: resolveDownloadErrorMessage(error, localize("com_knowledge.download_failed")),
    };

    return (
        <div className="pointer-events-none fixed inset-x-0 top-4 z-toast flex justify-center px-4">
            <section
                aria-label={localize("com_knowledge.folder_download.title")}
                className="pointer-events-auto w-full max-w-[480px] space-y-2 rounded-xl bg-fill-1 px-4 py-3 shadow-popup"
            >
                <p role="status" aria-live="polite" className="text-body text-text-1">
                    {descriptions[phase]}
                </p>
                {(folders > 0 || skipped > 0 || failed > 0) && (
                    <ul className="space-y-1 text-body-sm text-text-2">
                        {folders > 0 && <li>{localize("com_knowledge.folder_download.folders", { count: folders })}</li>}
                        {skipped > 0 && <li>{localize("com_knowledge.folder_download.skipped", { count: skipped })}</li>}
                        {failed > 0 && <li>{localize("com_knowledge.folder_download.failed", { count: failed })}</li>}
                    </ul>
                )}
                <div className="flex flex-wrap items-center justify-end gap-2">
                    <Button size="small" color="default" variant="outlined" onClick={onClose}>
                        {localize("com_knowledge.close")}
                    </Button>
                    {phase === "choose_again" && (
                        <>
                            <Button size="small" color="default" variant="outlined" onClick={onUseZip}>
                                {localize("com_knowledge.folder_download.use_zip")}
                            </Button>
                            <Button size="small" onClick={onChooseAgain}>
                                {localize("com_knowledge.folder_download.choose_again")}
                            </Button>
                        </>
                    )}
                    {canRetry && (
                        <Button size="small" onClick={onRetry}>{localize("com_knowledge.retry")}</Button>
                    )}
                </div>
            </section>
        </div>
    );
}
