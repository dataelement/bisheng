import { useTranslation } from "react-i18next";

/** F007: the 「来源」 and 「状态」 cells shared by the plugin and workbench tables. */
export interface MarketOrigin {
    /** Workbenches carry `source`; plugins only know whether an employee imported them. */
    source?: "import" | "cloud";
    publisher_user_id?: number | null;
    publisher_name?: string | null;
    disabled?: boolean;
    review_state?: "approved" | "pending" | "rejected";
    review_reason?: string | null;
}

export function originLabel(row: MarketOrigin, t: (key: string, options?: Record<string, unknown>) => string): string {
    const who = row.publisher_name || (row.publisher_user_id ? `#${row.publisher_user_id}` : "");
    if (row.source === "cloud") return t("originPublished", { who });
    if (row.publisher_user_id) return t("originEmployeeImport", { who });
    return t("originAdminImport");
}

export function statusLabel(row: MarketOrigin, t: (key: string) => string): { label: string; tone: "ok" | "muted" | "warn" } {
    if (row.review_state === "pending") return { label: t("statusPending"), tone: "warn" };
    if (row.review_state === "rejected") return { label: t("statusRejected"), tone: "warn" };
    if (row.disabled) return { label: t("statusDisabled"), tone: "muted" };
    return { label: t("statusOnline"), tone: "ok" };
}

/** Employee rows (the `Pick` halves of the row unions) carry none of these fields and read as administrator imports. */
interface CellProps {
    row: object;
}

export function OriginCell({ row }: CellProps) {
    const { t } = useTranslation("dshMarket");
    return <td className="p-4 whitespace-nowrap">{originLabel(row as MarketOrigin, t)}</td>;
}

export function StatusCell({ row: raw }: CellProps) {
    const { t } = useTranslation("dshMarket");
    const row = raw as MarketOrigin;
    const status = statusLabel(row, t);
    const tone = status.tone === "ok" ? "text-green-700" : status.tone === "warn" ? "text-amber-700" : "text-muted-foreground";
    return <td className={`p-4 whitespace-nowrap ${tone}`}>
        {status.label}
        {row.review_state === "rejected" && row.review_reason && <p className="text-xs text-muted-foreground max-w-xs">{row.review_reason}</p>}
    </td>;
}
