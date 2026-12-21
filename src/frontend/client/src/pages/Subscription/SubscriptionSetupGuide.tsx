import { Alert, Button } from "@bisheng/ui";
import { QRCodeSVG } from "qrcode.react";
import { useState } from "react";
import { useLocalize } from "~/hooks";

// The backend sends the setup guide link only to system admins, and only while
// the subscription service key is missing; the copy never names the vendor so
// white-labelled deployments stay unbranded.

const BANNER_DISMISSED_KEY = "subscription-setup-banner-dismissed";

function openGuide(url: string) {
    window.open(url, "_blank", "noopener,noreferrer");
}

interface SetupGuideCardProps {
    url: string;
}

/** Replaces the add-source panel's empty state when an admin hits 19009. */
export function SetupGuideCard({ url }: SetupGuideCardProps) {
    const localize = useLocalize();
    return (
        <div className="flex min-h-full flex-col justify-center gap-5 px-5 py-8">
            <div className="flex flex-col gap-1">
                <h3 className="text-h4 font-medium text-text-1">{localize("com_subscription.setup_guide_title")}</h3>
                <p className="text-body text-text-3">{localize("com_subscription.setup_guide_desc")}</p>
            </div>
            <div className="flex items-center gap-4">
                {/* White plate keeps the quiet zone scannable in dark mode too. */}
                <div className="shrink-0 rounded-lg bg-white p-1.5 ring-1 ring-border-base">
                    <QRCodeSVG value={url} size={112} marginSize={1} aria-hidden />
                </div>
                <div className="flex min-w-0 flex-col items-start gap-2">
                    <span className="text-body-sm text-text-3">{localize("com_subscription.setup_guide_scan")}</span>
                    <Button type="button" color="primary" variant="outlined" size="small" onClick={() => openGuide(url)}>
                        {localize("com_subscription.setup_guide_open")}
                    </Button>
                </div>
            </div>
        </div>
    );
}

interface SetupGuideBannerProps {
    url?: string;
}

/** Channel home top notice for admins; dismissal is remembered per browser. */
export function SetupGuideBanner({ url }: SetupGuideBannerProps) {
    const localize = useLocalize();
    const [dismissed, setDismissed] = useState(() => localStorage.getItem(BANNER_DISMISSED_KEY) === "1");
    if (!url || dismissed) return null;
    return (
        <Alert
            type="info"
            description={localize("com_subscription.setup_guide_banner")}
            actions={[{ label: localize("com_subscription.setup_guide_open"), onClick: () => openGuide(url) }]}
            closable
            closeLabel={localize("com_ui_close")}
            onClose={() => {
                localStorage.setItem(BANNER_DISMISSED_KEY, "1");
                setDismissed(true);
            }}
        />
    );
}
