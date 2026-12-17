import { useStartupLayer } from "@bisheng/ui/page-loading";
import { LoadingIcon } from "./index";

export function StartupLoading() {
    const layer = document.getElementById("brand-startup-layer");
    useStartupLayer(layer);

    return (
        <div role="status" aria-busy="true" className="pointer-events-none fixed inset-0 flex items-center justify-center">
            {!layer && <LoadingIcon className="size-20 text-primary" />}
        </div>
    );
}
