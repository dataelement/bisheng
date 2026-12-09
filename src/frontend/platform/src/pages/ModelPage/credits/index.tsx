import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { userContext } from "@/contexts/userContext";
import { useDshBrowserConfig } from "@/hooks/useDshBrowserConfig";
import { canManageModelSettings } from "@/pages/ModelPage/manage/permissions";
import { useContext } from "react";
import { useTranslation } from "react-i18next";
import { Navigate } from "react-router-dom";
import { CreditAllocations } from "./CreditAllocations";
import { CreditConversion } from "./CreditConversion";

/** F030: credit settings live under the model menu because credits govern every model call. */
export function CreditsPage() {
    const { t } = useTranslation();
    const { user } = useContext(userContext);
    const { config, failed } = useDshBrowserConfig();
    if (!canManageModelSettings(user)) return <Navigate to="/model/management" replace />;
    if (!config) {
        return failed ? <p role="alert" className="p-6">{t("dsh.unavailable")}</p> : <LoadingState size="page" label={t("dsh.loading")} />;
    }
    if (!config.credit_billing_enabled) return <Navigate to="/model/management" replace />;
    return <div className="h-full overflow-y-auto px-6 py-5">
        <div className="space-y-6">
            <CreditConversion />
            <CreditAllocations />
        </div>
    </div>;
}
