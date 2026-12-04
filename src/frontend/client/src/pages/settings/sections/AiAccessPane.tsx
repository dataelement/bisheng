import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  deleteMcpTokenApi,
  getMcpTokenStatusApi,
  getPersonalTokenStatusApi,
} from "~/api/personalToken";
import { PersonalTokenDialog } from "~/components/PersonalTokenDialog";
import { Button } from "~/components/ui/Button";
import { NotificationSeverity } from "~/common";
import { useConfirm } from "~/Providers/ConfirmContext";
import { useToastContext } from "~/Providers/ToastContext";
import { useAuthContext, useLocalize } from "~/hooks";
import { useAiAccessUiEnabled, usePersonalTokenEnabled } from "~/hooks/useVersionManagementEnabled";
import { shouldShowAiAccessSection } from "./personalTokenEntry";

/**
 * "AI assistant access" settings section — the stable home for the personal
 * key lifecycle. Unlike the knowledge-page entry it stays visible while the
 * tenant switch is off, so a user whose assistant suddenly fails finds the
 * explanation here instead of a vanished entry.
 *
 * Two independent keys live here: the one the employee signs for their own AI
 * assistant, and the one an external connector (Qwen Office) issues on their
 * behalf. They occupy separate slots, so revoking one leaves the other alone.
 */
export function AiAccessPane() {
  const localize = useLocalize();
  const { user } = useAuthContext();
  const deploymentEnabled = usePersonalTokenEnabled();
  const uiEnabled = useAiAccessUiEnabled();
  const entryVisible = shouldShowAiAccessSection(deploymentEnabled, uiEnabled);
  const [searchParams, setSearchParams] = useSearchParams();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const disconnectingRef = useRef(false);
  const confirm = useConfirm();
  const { showToast } = useToastContext();
  const { data: status } = useQuery({
    queryKey: ["personal-token-status", user?.id],
    queryFn: getPersonalTokenStatusApi,
    enabled: entryVisible && !!user?.id,
    retry: false,
  });
  const { data: mcpStatus, refetch: refetchMcpStatus } = useQuery({
    queryKey: ["mcp-token-status", user?.id],
    queryFn: getMcpTokenStatusApi,
    enabled: entryVisible && !!user?.id,
    retry: false,
  });
  const tenantEnabled = status?.enabled === true;
  const connectRequested = searchParams.get("connect") === "1";

  useEffect(() => {
    if (entryVisible && connectRequested && tenantEnabled) {
      setDialogOpen(true);
      setSearchParams((previous) => {
        const next = new URLSearchParams(previous);
        next.delete("connect");
        return next;
      }, { replace: true });
    }
  }, [entryVisible, connectRequested, tenantEnabled, setSearchParams]);

  if (!entryVisible) return null;

  const token = status?.token ?? null;
  const statusText = !token
    ? localize("com_ai_access.status_none")
    : token.revoked_at
      ? localize("com_ai_access.status_revoked")
      : token.is_valid
        ? localize("com_ai_access.status_active")
        : localize("com_ai_access.status_expired");

  const mcpToken = mcpStatus?.token ?? null;
  const mcpStatusText = !mcpToken
    ? localize("com_ai_access.status_none")
    : mcpToken.revoked_at
      ? localize("com_ai_access.status_revoked")
      : mcpToken.is_valid
        ? localize("com_ai_access.status_active")
        : localize("com_ai_access.status_expired");

  const handleDisconnectMcp = async () => {
    // The guard is raised before the confirmation is awaited. A double click
    // would otherwise open two dialogs, and the second one would overwrite the
    // resolver of the first — leaving that promise pending forever.
    if (disconnectingRef.current) return;
    disconnectingRef.current = true;
    setDisconnecting(true);
    try {
      const confirmed = await confirm({
        title: localize("com_ai_access.mcp_disconnect"),
        description: localize("com_ai_access.mcp_disconnect_confirmation"),
        confirmText: localize("com_ai_access.mcp_disconnect"),
        variant: "destructive",
      });
      if (!confirmed) return;
      await deleteMcpTokenApi();
      await refetchMcpStatus();
      showToast({
        message: localize("com_ai_access.mcp_disconnected_toast"),
        severity: NotificationSeverity.SUCCESS,
      });
    } catch {
      showToast({
        message: localize("com_ai_access.action_failed"),
        severity: NotificationSeverity.ERROR,
      });
    } finally {
      disconnectingRef.current = false;
      setDisconnecting(false);
    }
  };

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
      {/* The MCP token lives outside the tenant switch above: revoking it is
          allowed even when the tenant has personal tokens turned off, so the
          employee must keep a way to drop it. */}
      <section className="flex flex-col gap-3 rounded-xl border border-border-base p-4">
        <div className="flex items-center justify-between gap-4">
          <span className="text-sm text-text-1">{localize("com_ai_access.mcp_title")}</span>
          <div className="flex shrink-0 items-center gap-3">
            <span className="text-sm text-text-3">{mcpStatusText}</span>
            {mcpToken ? (
              <Button
                color="danger"
                variant="text"
                loading={disconnecting}
                onClick={handleDisconnectMcp}
              >
                {localize("com_ai_access.mcp_disconnect")}
              </Button>
            ) : null}
          </div>
        </div>
        <p className="text-sm text-text-3">{localize("com_ai_access.mcp_desc")}</p>
      </section>
      <PersonalTokenDialog open={dialogOpen} onOpenChange={setDialogOpen} />
    </div>
  );
}
