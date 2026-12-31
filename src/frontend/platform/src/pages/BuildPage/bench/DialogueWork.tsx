// DialogueWork.tsx
import { ChevronRight } from "lucide-react";
import { Tabs } from "@bisheng/ui";
import { lazy, Suspense, useContext, useEffect, useState } from "react";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { userContext } from "@/contexts/userContext";
import { locationContext } from "@/contexts/locationContext";
import { DshTenantScope } from "@/pages/SystemPage/dsh/DshTenantScope";
import { useTranslation } from "react-i18next";
import { AppCenter } from "./AppCenter";
import Index from "./index";
import KnowledgeSpace from "./KnowledgeSpace";
import Subscribe from "./Subscribe";

const NavigationEditor = lazy(async () => ({ default: (await import("./navigation/NavigationEditor")).NavigationEditor }));

export default function DialogueWork() {
    const { user } = useContext(userContext);
    const { appConfig } = useContext(locationContext);
    const canPublish = user?.is_global_super === true || user?.is_child_admin === true;
    const [selected, setActiveTab] = useState("navigation");
    const activeTab = selected === "navigation" && !canPublish ? "client" : selected;
    const { t, i18n } = useTranslation();
    useEffect(() => {
        i18n.loadNamespaces("tool");
    }, [i18n]);

    const navigation = activeTab === "navigation";
    return (
        <div className={navigation ? "flex h-full w-full min-h-0 flex-col px-6" : "w-full h-full px-2 pt-4 relative"}>
            {navigation && <div className="flex items-center gap-1.5 pt-[15px] pb-1 text-body-sm text-text-2">
                {t("log.systemIdEnum.build")}<ChevronRight size={14}/><strong className="font-medium text-text-1">{t("build.workbench")}</strong>
            </div>}
            <div className={navigation ? "flex shrink-0 items-center gap-3" : "mb-4 flex items-center gap-3"}>
                <Tabs
                    activeKey={activeTab}
                    onChange={setActiveTab}
                    aria-label={t("build.workbench")}
                    items={[
                        ...(canPublish ? [{ key: "navigation", label: t("enterpriseNav.title") }] : []),
                        { key: "client", label: t("bench.home") },
                        { key: "knowledgeSpace", label: t("bench.knowledgeSpace") },
                        { key: "subscribe", label: t("bench.subscribe") },
                        { key: "appCenter", label: t("bench.appCenter") },
                    ]}
                />
            </div>
            {activeTab === "client" && <Index />}
            {activeTab === "knowledgeSpace" && <KnowledgeSpace />}
            {activeTab === "subscribe" && <Subscribe />}
            {activeTab === "appCenter" && <AppCenter />}
            {canPublish && activeTab === "navigation" && (
                <div className="min-h-0 flex-1">
                    <Suspense fallback={<LoadingState label={t("dsh.loading")} />}>
                        <DshTenantScope>
                            {tenantId => <NavigationEditor tenantId={tenantId} multiTenant={!!appConfig.multiTenantEnabled} />}
                        </DshTenantScope>
                    </Suspense>
                </div>
            )}
        </div>
    );
}
