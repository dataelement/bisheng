import { Switch } from "@bisheng/ui";
import { notification } from "@bisheng/ui";
import { getMarketInstallPolicy, setMarketInstallPolicy } from "@/controllers/API/dshMarket";
import type { MarketInstallPolicy } from "@/controllers/API/dshMarket";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

type InstallPolicyField = "allow_third_party_plugins" | "allow_third_party_workbenches";

interface InstallPolicySettingsProps {
    tenant: number;
    /** Which switches this card shows; the plugin page and the workbench page each show their own. */
    fields: readonly InstallPolicyField[];
}

export function InstallPolicySettings({ tenant, fields }: InstallPolicySettingsProps) {
    const { t } = useTranslation("dshMarket");
    const [policy, setPolicy] = useState<MarketInstallPolicy | null>(null);
    const [pending, setPending] = useState(false);
    const [error, setError] = useState(false);
    const [revision, setRevision] = useState(0);

    useEffect(() => {
        const controller = new AbortController();
        setPolicy(null);
        setError(false);
        getMarketInstallPolicy(tenant, controller.signal)
            .then(value => { if (!controller.signal.aborted) setPolicy(value); })
            .catch(() => { if (!controller.signal.aborted) setError(true); });
        return () => controller.abort();
    }, [tenant, revision]);

    async function handleChange(field: InstallPolicyField, allowed: boolean) {
        if (!policy || pending) return;
        setPending(true);
        try {
            const saved = await setMarketInstallPolicy(tenant, field, allowed);
            setPolicy(saved);
        } catch {
            notification.open({ title: t("policySaveFailed"), description: "", type: "error" });
            setRevision(value => value + 1);
        } finally {
            setPending(false);
        }
    }

    return <section className="rounded-lg border p-4 space-y-3" aria-label={t("installPolicy")}>
        <h2 className="font-semibold">{t("installPolicy")}</h2>
        {error && <button type="button" className="text-sm text-destructive" onClick={() => setRevision(value => value + 1)}>{t("policyLoadFailed")}</button>}
        {fields.map(field => <div key={field} className="flex min-h-11 items-center justify-between gap-4">
            <label htmlFor={field} className="cursor-pointer text-sm">{t(field)}</label>
            <Switch id={field} checked={policy?.[field] ?? false} disabled={!policy || pending}
                onCheckedChange={allowed => void handleChange(field, allowed)} />
        </div>)}
    </section>;
}
