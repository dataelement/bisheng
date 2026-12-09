import { Alert, Button, Tag, toast } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { getSelfcheckReport, listSelfcheckRuns, type SelfcheckReportItem } from "@/controllers/API/onboarding";

// Deployment-file items an operator fixes; labels are UI copy, results come from the latest report.
const OPS_ITEMS = ["INF-004", "INF-005", "INF-006", "INF-007", "INF-008", "INF-009", "INF-011", "INF-012", "IAM-005"];
const FAILED = new Set(["fail", "ops"]);

type Lamp = "ok" | "bad" | "none";

const LAMP_CLASS: Record<Lamp, string> = {
    ok: "bg-success",
    bad: "bg-warning",
    none: "border border-border-deep bg-transparent",
};

/**
 * Step 1 (AC-08). The backend has no ops-only check, and a required run here would create test data
 * before models exist, so this step shows the latest finished run; the required run at the end of the guide checks them.
 * shortcut: shows the last report instead of running probes on entry, upgrade when the backend offers an ops-only probe call.
 */
async function latestReportItems(): Promise<SelfcheckReportItem[] | null> {
    const runs = await listSelfcheckRuns();
    const finished = runs.find((run) => run.status !== "running");
    if (!finished) return null;
    const report = await getSelfcheckReport(finished.id);
    const byId = new Map(report.domains.flatMap((domain) => domain.items).map((item) => [item.id, item]));
    return OPS_ITEMS.map((id) => byId.get(id)).filter((item): item is SelfcheckReportItem => Boolean(item));
}

export function StepOps() {
    const { t } = useTranslation("onboarding");
    const { data: items, isInitialLoading } = useQuery({
        queryKey: ["onboarding", "ops-report"],
        queryFn: latestReportItems,
    });
    const byId = new Map((items ?? []).map((item) => [item.id, item]));
    const failed = (items ?? []).filter((item) => FAILED.has(item.status));
    const lamp = (id: string): Lamp => {
        const status = byId.get(id)?.status;
        if (!status || !["pass", ...FAILED].includes(status)) return "none";
        return FAILED.has(status) ? "bad" : "ok";
    };

    const handleCopy = async () => {
        const text = failed
            .map((item) => `${item.id} ${item.name}\n${item.ops_key ? `  ${item.ops_key}\n` : ""}  ${item.fix_hint ?? ""}`)
            .join("\n");
        try {
            await navigator.clipboard.writeText(text);
            toast.show({ type: "success", message: t("ops.copied", { count: failed.length }) });
        } catch {
            toast.show({ type: "warning", message: t("ops.copyBlocked") });
        }
    };

    if (isInitialLoading) return <p className="text-text-3">{t("loading")}</p>;

    return (
        <div className="flex flex-col gap-4" data-testid="onboarding-ops">
            {!items && <Alert type="info" description={t("ops.notChecked")} />}
            {items && (
                <p className="font-medium" data-testid="onboarding-ops-conclusion">
                    {failed.length ? t("ops.someFailed", { count: failed.length }) : t("ops.allPassed")}
                </p>
            )}
            {failed.map((item) => (
                <div key={item.id} className="rounded-lg bg-warning-tint px-4 py-3" data-testid="onboarding-ops-failure">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{item.name}</span>
                        <Tag color="warning" size="small">{t("ops.needsOps")}</Tag>
                    </div>
                    {item.reason && <p className="mt-1 text-sm text-text-2">{item.reason}</p>}
                    {item.ops_key && (
                        <p className="mt-1 text-sm">
                            <span className="text-text-3">{t("ops.configKey")}</span>{" "}
                            <code className="font-mono">{item.ops_key}</code>
                        </p>
                    )}
                    {item.fix_hint && <p className="mt-1 text-sm text-text-2">{item.fix_hint}</p>}
                </div>
            ))}
            {failed.length > 0 && (
                <div>
                    <Button variant="outlined" color="default" onClick={handleCopy} data-testid="onboarding-ops-copy">
                        {t("ops.copy")}
                    </Button>
                </div>
            )}
            <div className="grid grid-cols-2 gap-2 rounded-xl border border-border-base bg-bg-page p-4 sm:grid-cols-3">
                {OPS_ITEMS.map((id) => (
                    <div key={id} className="flex items-center gap-2 text-sm" data-testid="onboarding-ops-lamp" data-status={lamp(id)}>
                        <span aria-hidden className={`size-2.5 shrink-0 rounded-full ${LAMP_CLASS[lamp(id)]}`} />
                        <span>{t(`ops.items.${id}`)}</span>
                        <span className="sr-only">{t(`ops.lamp.${lamp(id)}`)}</span>
                    </div>
                ))}
            </div>
        </div>
    );
}
