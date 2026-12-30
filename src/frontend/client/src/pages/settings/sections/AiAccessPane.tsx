import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { getPersonalTokenStatusApi } from "~/api/personalToken";
import { PersonalTokenDialog } from "~/components/PersonalTokenDialog";
import { Button } from "~/components/ui/Button";
import { useAuthContext, useLocalize } from "~/hooks";
import { usePersonalTokenEnabled } from "~/hooks/useVersionManagementEnabled";

/**
 * "AI assistant access" settings section — the stable home for the personal
 * key lifecycle. Unlike the knowledge-page entry it stays visible while the
 * tenant switch is off, so a user whose assistant suddenly fails finds the
 * explanation here instead of a vanished entry.
 */
export function AiAccessPane() {
  const localize = useLocalize();
  const { user } = useAuthContext();
  const deploymentEnabled = usePersonalTokenEnabled();
  const [searchParams, setSearchParams] = useSearchParams();
  const [dialogOpen, setDialogOpen] = useState(false);
  const statusQuery = useQuery({
    queryKey: ["personal-token-status", user?.id],
    queryFn: getPersonalTokenStatusApi,
    enabled: deploymentEnabled && !!user?.id,
    retry: false,
  });
  const { data: status } = statusQuery;
  const tenantEnabled = status?.enabled === true;
  const connectRequested = searchParams.get("connect") === "1";

  useEffect(() => {
    if (connectRequested && tenantEnabled) {
      setDialogOpen(true);
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        next.delete("connect");
        return next;
      }, { replace: true });
    }
  }, [connectRequested, tenantEnabled, setSearchParams]);

  if (!deploymentEnabled) return null;

  if (statusQuery.isLoading) {
    return (
      <SkeletonGroup label={localize("com_ui_loading")} local className="flex flex-col gap-4">
        <Skeleton width="72%" height={14} />
        <div className="flex items-center justify-between gap-4 rounded-xl border border-border-base p-4">
          <Skeleton width="38%" height={14} />
          <Skeleton width={96} height={32} radius={6} />
        </div>
      </SkeletonGroup>
    );
  }

  const token = status?.token ?? null;
  const statusText = !token
    ? localize("com_ai_access.status_none")
    : token.revoked_at
      ? localize("com_ai_access.status_revoked")
      : token.is_valid
        ? localize("com_ai_access.status_active")
        : localize("com_ai_access.status_expired");

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-text-3">{localize("com_ai_access.section_desc")}</p>
      {tenantEnabled ? (
        <section className="flex items-center justify-between gap-4 rounded-xl border border-border-base p-4">
          <div className="text-sm">
            <span className="text-text-3">{localize("com_ai_access.status_label")}: </span>
            <span className="text-text-1">{statusText}</span>
          </div>
          <Button variant={token ? "outline" : undefined} onClick={() => setDialogOpen(true)}>
            {localize(token ? "com_ai_access.manage" : "com_ai_access.guide_title")}
          </Button>
        </section>
      ) : (
        <section className="rounded-xl border border-dashed border-border-base bg-fill-1 p-4 text-sm text-text-2">
          {localize("com_ai_access.disabled_notice")}
        </section>
      )}
      <PersonalTokenDialog open={dialogOpen} onOpenChange={setDialogOpen} />
    </div>
  );
}
