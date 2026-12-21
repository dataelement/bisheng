import { Tag } from "@bisheng/ui";
import { useTranslation } from "react-i18next";
import type { InlineCheckResult } from "@/controllers/API/onboarding";

export const FAILED = new Set(["fail", "ops"]);
const TAG_COLOR = { pass: "success", fail: "danger", ops: "warning", skip: "default", disabled: "default" } as const;

/** Inline check results; a failure shows its reason, config key and fix hint (backend copy, Chinese only). */
export function CheckRows({ rows, opsFailures = false }: { rows: InlineCheckResult[]; opsFailures?: boolean }) {
    const { t } = useTranslation("onboarding");
    return (
        <div className="flex flex-col gap-2">
            {rows.map((row) => {
                const failed = FAILED.has(row.status);
                // In step 1 every failure is a deployment-file problem an operator fixes.
                const label = failed && opsFailures ? "ops" : row.status;
                return (
                    <div key={row.id} className={`rounded-lg px-4 py-3 ${failed ? "bg-warning-tint" : "border border-border-base bg-bg-page"}`} data-testid="onboarding-check-row" data-status={row.status}>
                        <div className="flex flex-wrap items-center gap-2">
                            <span className="font-medium">{row.title}</span>
                            <Tag size="small" color={failed && opsFailures ? "warning" : TAG_COLOR[row.status] ?? "default"}>
                                {t(`check.status.${label}`)}
                            </Tag>
                        </div>
                        {row.reason && <p className="mt-1 text-sm text-text-2">{row.reason}</p>}
                        {failed && row.ops_key && (
                            <p className="mt-1 text-sm">
                                <span className="text-text-3">{t("check.configKey")}</span> <code className="font-mono">{row.ops_key}</code>
                            </p>
                        )}
                        {failed && row.fix_hint && (
                            <p className="mt-1 text-sm text-text-2">
                                <span className="text-text-3">{t("check.fixHint")}</span> {row.fix_hint}
                            </p>
                        )}
                    </div>
                );
            })}
        </div>
    );
}
