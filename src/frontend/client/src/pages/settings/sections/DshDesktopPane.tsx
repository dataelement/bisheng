import { DshDesktopPanel } from "~/components/dsh/DshDesktopPanel";
import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { useDshDesktop } from "~/hooks/useDshDesktop";
import { useLocalize } from "~/hooks";

/**
 * The DSH desktop entry. It used to hang off the account pop menu, which this
 * line replaced with the settings page, so it lives here as its own section.
 * The nav item only appears when the deployment reports DSH management on, so
 * reaching this pane with DSH off means a stale link: render nothing rather
 * than an entry that cannot launch.
 */
export function DshDesktopPane() {
  const localize = useLocalize();
  const { enabled, isLoading, creditBillingEnabled, downloadUrl, launchUrl } = useDshDesktop();
  if (isLoading) {
    return (
      <SkeletonGroup label={localize("com_ui_loading")} local className="flex flex-col gap-4">
        <div className="flex gap-2">
          <Skeleton width={112} height={32} radius={6} />
          <Skeleton width={112} height={32} radius={6} />
        </div>
        <Skeleton width="100%" height={180} radius={8} />
      </SkeletonGroup>
    );
  }
  if (!enabled) {
    return null;
  }
  return (
    <div className="flex flex-col gap-4">
      <DshDesktopPanel
        downloadUrl={downloadUrl}
        launchUrl={launchUrl}
        creditBillingEnabled={creditBillingEnabled ?? enabled}
      />
    </div>
  );
}
