import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { getCreditRules, getPolicySubjects, saveCreditRule, type CreditRule, type PolicySubject } from "@/controllers/API/dshUnified";
import { managementRequestScope } from "@/controllers/managementScope";
import { USER_CREDITS_QUERY_KEY } from "@/pages/SystemPage/dsh/UserCreditsCard";
import { getDshRequestErrorKey } from "@/utils/dshRequestError";
import { Button, Input, Segmented, toast } from "@bisheng/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { CreditAllocationDialog, type AllocationTarget } from "./CreditAllocationDialog";
import { UserMonthBalance } from "./UserMonthBalance";

export const CREDIT_RULES_QUERY_KEY = "dsh-credit-rules";
export const POLICY_SUBJECTS_QUERY_KEY = "dsh-policy-subjects";
type Kind = PolicySubject["kind"];
const KIND_LABEL: Record<Kind, string> = { USER: "dsh.byUser", DEPARTMENT: "dsh.byDepartment", GROUP: "dsh.byGroup" };
const COLUMN_LABEL: Record<Kind, string> = { USER: "dsh.unified.userTab", DEPARTMENT: "dsh.unified.DEPARTMENT", GROUP: "dsh.unified.GROUP" };

export function useCreditFormat() {
    const { i18n } = useTranslation();
    const number = new Intl.NumberFormat(i18n.language, { maximumFractionDigits: 6 });
    return (value: string) => number.format(Number(value));
}

/** F030: allocations are the page's main job; adding and editing happen in a dialog. */
export function CreditAllocations() {
    const { t } = useTranslation();
    const queryClient = useQueryClient();
    const format = useCreditFormat();
    const scope = managementRequestScope();
    const [kind, setKind] = useState<Kind>("USER");
    const [search, setSearch] = useState("");
    const [dialog, setDialog] = useState<AllocationTarget | null>(null);
    const [toggling, setToggling] = useState<string | null>(null);
    // The list follows changes made elsewhere when the administrator comes back to the tab.
    const rules = useQuery({
        queryKey: [CREDIT_RULES_QUERY_KEY, scope],
        queryFn: ({ signal }) => getCreditRules(signal),
        refetchOnWindowFocus: true,
    });
    const subjects = useQuery({
        queryKey: [POLICY_SUBJECTS_QUERY_KEY, scope],
        queryFn: ({ signal }) => getPolicySubjects(signal),
        refetchOnWindowFocus: true,
    });
    const refresh = () => {
        void queryClient.invalidateQueries([CREDIT_RULES_QUERY_KEY]);
        // Any allowance can change a member's balance, department and group ones included.
        void queryClient.invalidateQueries([USER_CREDITS_QUERY_KEY]);
    };
    const nameOf = (rule: CreditRule) => rule.name
        ?? (rule.subject_type === "GROUP" ? t("dsh.creditsPage.deletedGroup") : `#${rule.subject_id}`);
    const keyword = search.trim().toLocaleLowerCase();
    const rows = (rules.data ?? []).filter(rule => rule.subject_type === kind
        && (kind !== "USER" || !keyword || nameOf(rule).toLocaleLowerCase().includes(keyword)));
    const allRows = (rules.data ?? []).filter(rule => rule.subject_type === kind);

    const toggle = async (rule: CreditRule) => {
        const key = `${rule.subject_type}:${rule.subject_id}`;
        setToggling(key);
        try {
            await saveCreditRule({ kind: rule.subject_type, id: rule.subject_id }, {
                version: rule.version, enabled: !rule.enabled, monthly_credits: rule.monthly_credits,
            });
            toast.show({ type: "success", message: t(rule.enabled ? "dsh.creditsPage.disabledToast" : "dsh.creditsPage.enabledToast") });
            refresh();
        } catch (reason) {
            toast.show({ type: "error", message: t(getDshRequestErrorKey(reason) ?? "dsh.unavailable") });
        } finally {
            setToggling(null);
        }
    };

    const loading = rules.isLoading || subjects.isLoading;
    const columns = kind === "USER" ? 5 : 3;
    return <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
            <Segmented value={kind} aria-label={t("dsh.unified.scope")} onChange={value => { setKind(value as Kind); setSearch(""); }}
                options={(Object.keys(KIND_LABEL) as Kind[]).map(value => ({ value, label: t(KIND_LABEL[value]) }))} />
            <div className="flex items-center gap-3">
                {kind === "USER" && <Input className="w-56" value={search} aria-label={t("dsh.unified.searchUser")}
                    placeholder={t("dsh.unified.searchUser")} prefix={<Search className="size-4 text-muted-foreground" aria-hidden="true" />}
                    onChange={event => setSearch(event.target.value)} />}
                <Button disabled={loading || rules.isError} onClick={() => setDialog({ kind })}>{t("dsh.unified.addCredits")}</Button>
            </div>
        </div>
        <p className="text-sm text-muted-foreground">{t("dsh.creditsPage.ruleHelp")}</p>
        {loading ? <LoadingState size="panel" label={t("dsh.loading")} /> : <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
                <thead><tr className="h-11 bg-muted/50 text-muted-foreground">
                    <th className="px-4 font-medium">{t(COLUMN_LABEL[kind])}</th>
                    <th className="w-44 pr-6 text-right font-medium">{t("dsh.unified.monthlyCredits")}</th>
                    {kind === "USER" && <>
                        <th className="w-36 pr-6 text-right font-medium">{t("dsh.unified.monthUsed")}</th>
                        <th className="w-44 pr-6 text-right font-medium">{t("dsh.unified.monthRemaining")}</th>
                    </>}
                    <th className="w-36" />
                </tr></thead>
                <tbody>
                    {rules.isError && <tr><td colSpan={columns} role="alert" className="py-12 text-center text-muted-foreground">
                        {t("dsh.unavailable")}
                        <Button variant="link" size="small" className="ml-2 h-auto px-0" onClick={() => void rules.refetch()}>{t("dsh.pricing.refresh")}</Button>
                    </td></tr>}
                    {rows.map(rule => {
                        const key = `${rule.subject_type}:${rule.subject_id}`;
                        return <tr key={key} className="h-14 border-b last:border-b-0">
                            <td className="px-4">
                                <span className="inline-flex items-center gap-2">
                                    {nameOf(rule)}
                                    {!rule.enabled && <span className="rounded bg-muted px-1.5 text-xs text-muted-foreground">{t("dsh.unified.no")}</span>}
                                </span>
                            </td>
                            <td className="pr-6 text-right tabular-nums">{format(rule.monthly_credits)}</td>
                            {kind === "USER" && <UserMonthBalance userId={rule.subject_id} ruleCredits={rule.monthly_credits} ruleEnabled={rule.enabled} />}
                            <td className="pr-4">
                                <div className="flex justify-end gap-1">
                                    {rule.name !== null && rule.name !== undefined && <Button variant="text" size="small" disabled={toggling === key}
                                        onClick={() => setDialog({ kind, rule })}>{t("dsh.unified.edit")}</Button>}
                                    <Button variant="text" size="small" loading={toggling === key} onClick={() => void toggle(rule)}>
                                        {t(rule.enabled ? "dsh.creditsPage.disable" : "dsh.creditsPage.enable")}
                                    </Button>
                                </div>
                            </td>
                        </tr>;
                    })}
                    {!rules.isError && rows.length === 0 && <tr><td colSpan={columns} className="py-12 text-center text-muted-foreground">
                        {keyword && allRows.length ? t("dsh.creditsPage.noMatch") : <>
                            <p>{t("dsh.creditsPage.empty")}</p>
                            <Button className="mt-3" variant="outlined" onClick={() => setDialog({ kind })}>{t("dsh.unified.addCredits")}</Button>
                        </>}
                    </td></tr>}
                </tbody>
            </table>
        </div>}
        {dialog && <CreditAllocationDialog target={dialog} rules={rules.data ?? []} options={subjects.data ?? []}
            onSaved={refresh} onClose={() => setDialog(null)} />}
    </section>;
}
