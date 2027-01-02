/**
 * F007 — `/build/plugins/workbenches/:workbenchId`: the full detail page of a cloud
 * workbench. It is the hosted-application page (the service behind the workbench)
 * rendered in cloud mode; the enterprise workbench record decides the actions.
 */
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { getMarketContext } from "@/controllers/API/dshMarket";
import { getMarketWorkbench, type MarketWorkbenchDetail } from "@/controllers/API/dshWorkbenches";
import type { HostedAppBoundWorkbench } from "@/controllers/API/hostedApp";
import { HostedAppDetail } from "@/pages/BuildPage/hostedApp";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";

function asBound(detail: MarketWorkbenchDetail): HostedAppBoundWorkbench {
    return {
        id: detail.id,
        revision: detail.revision,
        package_name: detail.package_name,
        workbench_key: detail.workbench_key,
        legacy_id: detail.legacy_id,
        identity_kind: detail.identity_kind,
        display_name: detail.display_name,
        current_version: { id: detail.current_version.id, version: detail.current_version.version },
        source: detail.source ?? "import",
        publisher_user_id: detail.publisher_user_id ?? null,
        publisher_name: detail.publisher_name ?? null,
        disabled: detail.disabled ?? false,
        review_state: detail.review_state ?? "approved",
        updated_at: detail.updated_at,
        star_count: detail.star_count,
        download_count: detail.download_count,
    };
}

export function CloudWorkbenchDetailPage() {
    const { t } = useTranslation(["dshMarket", "bs"]);
    const { workbenchId } = useParams();
    const [tenant, setTenant] = useState<number | null>(null);
    const [workbench, setWorkbench] = useState<MarketWorkbenchDetail | null>(null);
    const [error, setError] = useState<"not_found" | "failed" | null>(null);
    const [refresh, setRefresh] = useState(0);
    const reload = useCallback(() => setRefresh(value => value + 1), []);

    useEffect(() => {
        if (!workbenchId) { setError("not_found"); return; }
        let active = true;
        getMarketContext().then(async context => [context, await getMarketWorkbench(workbenchId, context.tenant_id)] as const)
            .then(([context, detail]) => {
                if (!active) return;
                setTenant(context.tenant_id);
                setWorkbench(detail);
                setError(detail.cloud?.app_id ? null : "not_found");
            })
            .catch(() => { if (active) setError("failed"); });
        return () => { active = false; };
    }, [workbenchId, refresh]);

    if (error) {
        return <div className="flex h-full items-center justify-center px-10">
            <p className="text-sm text-muted-foreground">
                {error === "not_found" ? t("cloudDetailNotBound") : t("loadFailed")}
            </p>
        </div>;
    }
    if (!workbench || tenant === null || !workbench.cloud?.app_id) {
        return <div className="flex h-full items-center justify-center"><LoadingState size="page" /></div>;
    }
    return <HostedAppDetail
        appId={workbench.cloud.app_id}
        cloudWorkbench={{ tenant, workbench: asBound(workbench), onChanged: reload }}
    />;
}

export default CloudWorkbenchDetailPage;
