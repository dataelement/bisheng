import { useEffect } from "react";
import { Skeleton } from "@bisheng/ui";
import { useLocalize } from "~/hooks";
import { usePersonalStorageQuota } from "~/hooks/usePersonalStorageQuota";
import { cn } from "~/utils";

/**
 * Personal storage capacity, summed across every knowledge space the user has
 * files in — it belongs to the user, not to the space they happen to be
 * viewing, which is why it lives in personal settings rather than a space page.
 */
export function StorageSection() {
    const localize = useLocalize();
    const quota = usePersonalStorageQuota();

    // The quota can change from any knowledge-space upload/delete; refetch on entry.
    const { refresh } = quota;
    useEffect(() => {
        void refresh();
    }, [refresh]);

    const { status, usedText, totalText, percent } = quota;

    const unlimited = status === "unlimited";
    // Bar color per state: normal = green, warning = orange, full/exceeded = red.
    const barColor =
        status === "warning"
            ? "bg-warning"
            : status === "full" || status === "exceeded"
                ? "bg-danger"
                : "bg-success";
    const hintKey =
        status === "full"
            ? "com_storage_quota.full_hint"
            : status === "exceeded"
                ? "com_storage_quota.exceeded_hint"
                : null;

    return (
        <div>
            <div className="flex min-h-6 items-center justify-between gap-4">
                <span className="text-[14px] text-[#1d2129]">
                    {localize("com_storage_quota.title")}
                </span>
                {quota.loading ? (
                    <div className="w-[220px]" aria-busy="true">
                        <span role="status" className="sr-only">{localize("com_ui_loading")}</span>
                        <Skeleton width="100%" height={14} />
                    </div>
                ) : (
                    <p className="text-right text-[14px] leading-6 tabular-nums text-[#86909c]">
                        {status === "unknown"
                            ? "—"
                            : localize("com_storage_quota.usage", {
                                0: usedText,
                                1: unlimited ? localize("com_storage_quota.unlimited") : totalText,
                            })}
                    </p>
                )}
            </div>
            {!quota.loading && status !== "unknown" && !unlimited && (
                <div className="mt-2 h-2 w-full overflow-hidden rounded-full bg-fill-2">
                    <div
                        className={cn("h-full rounded-full", barColor)}
                        style={{ width: `${percent}%` }}
                    />
                </div>
            )}
            {!quota.loading && hintKey && (
                <p className="mt-2 text-[12px] leading-[18px] text-[#86909c]">
                    {localize(hintKey)}
                </p>
            )}
        </div>
    );
}
