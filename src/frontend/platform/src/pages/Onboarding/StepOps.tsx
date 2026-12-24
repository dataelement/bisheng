import { Button, toast } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { runEnvChecks, type InlineCheckResult } from "@/controllers/API/onboarding";
import { copyText } from "@/utils";
import { CheckRows, FAILED } from "./CheckRows";

type Lamp = "ok" | "bad" | "none";

const LAMP_CLASS: Record<Lamp, string> = {
    ok: "bg-success",
    bad: "bg-warning",
    none: "border border-border-deep bg-transparent",
};

const lampOf = (row: InlineCheckResult): Lamp => (FAILED.has(row.status) ? "bad" : row.status === "pass" ? "ok" : "none");

/** Text for the operations team: id, title, config key and fix hint of each failure (AC-08, AC-34). */
export function opsText(rows: InlineCheckResult[]): string {
    return rows
        .filter((row) => FAILED.has(row.status))
        .map((row) => [`${row.id} ${row.title}`, row.ops_key && `  ${row.ops_key}`, row.fix_hint && `  ${row.fix_hint}`].filter(Boolean).join("\n"))
        .join("\n");
}

/** Step 1 (AC-08): run the deployment-file probes on entry; failures never block the next step. */
export function StepOps() {
    const { t } = useTranslation("onboarding");
    const { data: rows, isFetching, refetch } = useQuery({
        queryKey: ["onboarding", "env-checks"],
        queryFn: runEnvChecks,
        staleTime: Infinity,
    });
    const failed = (rows ?? []).filter((row) => FAILED.has(row.status));

    const handleCopy = async () => {
        try {
            // copyText falls back to a hidden textarea: plain-http pages have no navigator.clipboard.
            await copyText(opsText(rows ?? []));
            toast.show({ type: "success", message: t("ops.copied", { count: failed.length }) });
        } catch {
            toast.show({ type: "warning", message: t("ops.copyBlocked") });
        }
    };

    if (!rows) return <p className="text-text-3" data-testid="onboarding-ops-running">{t("ops.running")}</p>;

    return (
        <div className="flex flex-col gap-4" data-testid="onboarding-ops">
            <div className="flex items-center gap-3">
                <p className="flex-1 font-medium" data-testid="onboarding-ops-conclusion">
                    {failed.length ? t("ops.someFailed", { count: failed.length }) : t("ops.allPassed")}
                </p>
                {failed.length > 0 && (
                    <Button variant="outlined" color="default" onClick={handleCopy} data-testid="onboarding-ops-copy">
                        {t("ops.copy")}
                    </Button>
                )}
                <Button variant="text" color="default" loading={isFetching} onClick={() => void refetch()} data-testid="onboarding-ops-recheck">
                    {t("ops.recheck")}
                </Button>
            </div>
            {failed.length > 0 && <CheckRows rows={failed} opsFailures />}
            <div className="grid grid-cols-2 gap-2 rounded-xl border border-border-base bg-bg-page p-4 sm:grid-cols-3">
                {rows.map((row) => (
                    <div key={row.id} className="flex items-center gap-2 text-sm" data-testid="onboarding-ops-lamp" data-status={row.status}>
                        <span aria-hidden className={`size-2.5 shrink-0 rounded-full ${LAMP_CLASS[lampOf(row)]}`} />
                        <span className="min-w-0 truncate" title={row.reason ?? undefined}>{row.title}</span>
                        <span className="sr-only">{t(`check.status.${row.status}`)}</span>
                    </div>
                ))}
            </div>
        </div>
    );
}
