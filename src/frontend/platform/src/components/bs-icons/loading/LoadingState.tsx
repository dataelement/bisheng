import { PageLoadingContext, usePageLoading, usePageLoadingScope } from "@bisheng/ui/page-loading";
import { useLayoutEffect, useRef, type ReactNode } from "react";
import { StartupLoading } from "./StartupLoading";
import { useTranslation } from "react-i18next";
import { cname } from "@/components/bs-ui/utils";
import { Loader2 } from "lucide-react";
import { LoadingIcon } from ".";

interface LoadingStateProps {
  size?: "page" | "panel" | "inline";
  /** Controls and operations keep their own feedback even in a panel-sized frame. */
  branded?: boolean;
  label?: string;
  className?: string;
}

const frames = {
  page: "flex h-full min-h-0 w-full flex-1 items-center justify-center",
  panel: "flex min-h-32 w-full items-center justify-center",
  inline: "inline-flex size-4 shrink-0 items-center justify-center align-middle",
};
const icons = { page: "size-20", panel: "size-10", inline: "size-4" };

export function LoadingState({ size = "panel", branded = true, label, className }: LoadingStateProps) {
  const { t } = useTranslation("bs");
  const delegated = usePageLoading(size === "page" && branded);
  return (
    <span
      data-page-loading={delegated || undefined}
      role="status"
      aria-label={label ?? t("loading")}
      aria-busy="true"
      className={cname(frames[size], className)}
    >
      {!delegated && <span aria-hidden="true" className={cname("inline-flex", size !== "inline" && branded && "bs-loading-delay")}>
        {size === "inline" || !branded ? (
          <Loader2 className="size-4 shrink-0 animate-spin" />
        ) : (
          <LoadingIcon className={`${icons[size]} max-w-none shrink-0`} />
        )}
      </span>}
    </span>
  );
}

// On an in-app navigation the first waiting frame can be a tab or a
// nested content area. Keep its center when subsequent frames take over.
function PageIndicator() {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const overlay = ref.current;
    const origin = overlay?.parentElement?.querySelector("[data-page-loading]");
    if (!overlay?.parentElement || !origin) return;
    const frame = origin.getBoundingClientRect();
    if (!frame.width || !frame.height) return;
    const bounds = overlay.parentElement.getBoundingClientRect();
    const x = frame.left + frame.width / 2 - bounds.left;
    const y = frame.top + frame.height / 2 - bounds.top;
    if (x > 0 && x < bounds.width && y > 0 && y < bounds.height) {
      overlay.style.left = `${100 * x / bounds.width}%`;
      overlay.style.top = `${100 * y / bounds.height}%`;
    }
  }, []);
  return (
    <div ref={ref} aria-hidden="true" className="bs-loading-delay pointer-events-none absolute left-1/2 top-1/2 z-10">
      <div className="absolute size-20 -translate-x-1/2 -translate-y-1/2">
        <LoadingIcon className="size-20 text-primary" />
      </div>
    </div>
  );
}

export function PageLoadingBoundary({ children }: { children: ReactNode }) {
  const { register, busy, startup } = usePageLoadingScope(() =>
    document.getElementById("brand-startup-layer")?.hasAttribute("data-active") ?? false,
  );
  return (
    <PageLoadingContext.Provider value={register}>
      {children}
      {busy && (startup ? <StartupLoading /> : <PageIndicator />)}
    </PageLoadingContext.Provider>
  );
}
