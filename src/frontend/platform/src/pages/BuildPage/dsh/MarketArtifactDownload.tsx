import { downloadMarketArtifact } from "@/controllers/API/dshMarket";
import { showApiError } from "@/controllers/request";
import { Button } from "@bisheng/ui";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

interface MarketArtifactDownloadProps {
    resource: "plugins" | "workbenches";
    id: string;
    versionId: string;
    tenant: number;
}

export function MarketArtifactDownload({ resource, id, versionId, tenant }: MarketArtifactDownloadProps) {
    const { t } = useTranslation("dshMarket");
    const [busy, setBusy] = useState(false);
    const request = useRef<AbortController | null>(null);
    useEffect(() => () => request.current?.abort(), []);

    async function handleDownload() {
        if (request.current && !request.current.signal.aborted) return;
        const controller = new AbortController();
        request.current = controller;
        setBusy(true);
        try {
            const data = await downloadMarketArtifact(resource, id, versionId, tenant, controller.signal);
            if (controller.signal.aborted) return;
            const url = URL.createObjectURL(data);
            const link = document.createElement("a");
            link.href = url;
            link.download = resource === "workbenches" ? "workbench.tgz" : data.type === "application/gzip" ? "plugin.tgz" : "plugin.zip";
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 0);
        } catch (failure) {
            if (!controller.signal.aborted) showApiError(failure);
        } finally {
            if (!controller.signal.aborted) setBusy(false);
            controller.abort();
        }
    }

    return <Button variant="outlined" color="default" loading={busy} onClick={() => void handleDownload()}>
        {t("download")}
    </Button>;
}
