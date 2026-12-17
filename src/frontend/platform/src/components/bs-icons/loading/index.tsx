// @ts-strict-ignore
import React, { forwardRef } from "react";
import Load from "./Load.svg?react";
import { cname } from "../../bs-ui/utils";
import { withBrandBaseUrl } from "@/utils/brand";
import { BrandTickSpinner } from "./BrandTickSpinner";

export const LoadIcon = forwardRef<
    SVGSVGElement & { className: any },
    React.PropsWithChildren<{ className?: string }>
>(({ className, ...props }, ref) => {
    return <Load ref={ref} {...props} className={cname('text-gray-50 animate-spin', className)} />;
});


export const LOADING_PRESET = "/assets/bisheng/loading.svg";

export function supportsExtraAnimation(url: string) {
    return !!url && url !== withBrandBaseUrl(LOADING_PRESET) && url !== LOADING_PRESET
        && !/\.gif(?:[?#]|$)|^data:image\/gif/i.test(url);
}

interface LoadingIconProps {
    className?: string;
    config?: Window["BRAND_CONFIG"];
}

export const LoadingIcon = forwardRef<SVGSVGElement | HTMLImageElement, LoadingIconProps>(
    ({ className, config = window.BRAND_CONFIG, ...props }, ref) => {
        const url = config?.URLLoadingIcon || config?.loadingIcon || config?.loading?.icon?.url || "";
        const [failed, setFailed] = React.useState("");
        if (url && url !== failed) {
            const animation = config?.loading?.animation ?? config?.loadingAnimation;
            return (
                <img
                    key={url}
                    src={withBrandBaseUrl(url)}
                    ref={ref as React.ForwardedRef<HTMLImageElement>}
                    alt=""
                    width={80}
                    height={80}
                    {...props}
                    onError={() => setFailed(url)}
                    className={cname("bs-brand-image object-contain text-primary", className,
                        supportsExtraAnimation(url) && animation)}
                />
            );
        }
        return <BrandTickSpinner ref={ref as React.ForwardedRef<SVGSVGElement>} {...props} className={cname("text-primary", className)} />;
    }
);
