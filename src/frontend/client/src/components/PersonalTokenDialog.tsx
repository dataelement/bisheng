import { Outlined } from "bisheng-icons";
import { useEffect, useRef, useState } from "react";
import {
  deletePersonalTokenApi,
  getPersonalTokenGuideUrls,
  getPersonalTokenInstallPromptApi,
  getPersonalTokenStatusApi,
  issuePersonalTokenApi,
  type PersonalTokenIssued,
  type PersonalTokenItem,
  type PersonalTokenStatus,
} from "~/api/personalToken";
import {
  Button,
  Checkbox,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  TooltipAnchor,
} from "~/components/ui";
import { useConfirm } from "~/Providers/ConfirmContext";
import { useToastContext } from "~/Providers/ToastContext";
import { useAuthContext, useLocalize } from "~/hooks";
import { copyText } from "~/utils";
import assistantIcon from "./illustrations/ai-access/assistant.png";
import keyIcon from "./illustrations/ai-access/key.png";

export interface PersonalTokenDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

function formatDate(value: string | null): string {
  return value ? value.slice(0, 10) : "—";
}

const panel = "flex max-h-[calc(100dvh-32px)] w-[calc(100vw-32px)] max-w-[852px] flex-col gap-0 overflow-y-auto rounded-lg border-0 p-5 text-[#111111] dark:text-text-1 shadow-modal sm:p-10";
const title = "text-left text-2xl font-semibold leading-10 tracking-normal sm:text-[28px]";

function GuideIcon({ step }: { step: 1 | 2 }) {
  // The 3x plane export includes a transparent shadow beyond the 192px tile.
  return (
    <div aria-hidden="true" className="hidden size-16 overflow-hidden sm:block">
      {step === 1 ? (
        <img alt="" src={assistantIcon} className="-ml-[0.333px] h-auto w-[64.667px] max-w-none" />
      ) : (
        <img alt="" src={keyIcon} className="size-16" />
      )}
    </div>
  );
}

function CloseButton({ onClose, disabled }: { onClose: () => void; disabled?: boolean }) {
  const localize = useLocalize();
  return (
    <Button color="default" variant="text" iconOnly className="absolute right-3 top-4 text-[#333333] dark:text-text-2 sm:right-9 sm:top-9 [&_svg]:size-6"
      aria-label={localize("com_ui_close")} disabled={disabled} onClick={onClose}>
      <Outlined.Close />
    </Button>
  );
}

interface TokenRevealDialogProps {
  issued: PersonalTokenIssued | null;
  baseUrl: string;
  onClose: () => void;
  onCopy: (value: string, doneMessage?: string) => void;
}

function TokenRevealDialog({ issued, baseUrl, onClose, onCopy }: TokenRevealDialogProps) {
  const localize = useLocalize();
  const copyRef = useRef<HTMLButtonElement>(null);
  return (
    <Dialog open={issued !== null} onOpenChange={(nextOpen) => { if (!nextOpen) onClose(); }}>
      <DialogContent close={false} overlayClassName="z-[110]" className={`${panel} z-[110]`}
        onOpenAutoFocus={(event) => { event.preventDefault(); copyRef.current?.focus(); }}>
        <CloseButton onClose={onClose} />
        <div className="mb-7 flex shrink-0 flex-wrap items-center justify-between gap-x-4 pr-10">
          <DialogTitle className={title}>{localize("com_ai_access.reveal_title")}</DialogTitle>
          {issued && (
            <TooltipAnchor description={localize("com_ai_access.risk_banner")}>
              <Button color="default" variant="link" className="text-text-3"
                onClick={() => onCopy(localize("com_ai_access.copy_send_all_body", { key: issued.plaintext, baseUrl }), localize("com_ai_access.copy_send_all_done"))}>
                {localize("com_ai_access.copy_send_all")}
              </Button>
            </TooltipAnchor>
          )}
        </div>
        <DialogDescription className="rounded-lg bg-danger-tint px-6 py-4 text-sm font-semibold leading-[26px] text-danger">
          {localize("com_ai_access.once_banner")}
        </DialogDescription>
        {issued && (
          <div className="mt-6 flex shrink-0 flex-col gap-3 sm:flex-row">
            <div className="flex min-w-0 flex-1 items-center gap-4 rounded border border-border-base px-3 py-2 text-sm">
              <span className="shrink-0 text-text-3">{localize("com_ai_access.key_label")}</span>
              <code className="select-all overflow-x-auto whitespace-nowrap font-sans">{issued.plaintext}</code>
            </div>
            <Button ref={copyRef} color="primary" variant="solid" size="large" onClick={() => onCopy(issued.plaintext)}>
              <Outlined.Copy aria-hidden="true" />
              {localize("com_ai_access.copy_key")}
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

interface SecurityPledgeDialogProps {
  signerName?: string;
  personalOnly: boolean;
  onClose: () => void;
  onAccept?: () => void;
}

function SecurityPledgeDialog({ signerName, personalOnly, onClose, onAccept }: SecurityPledgeDialogProps) {
  const localize = useLocalize();
  const [acknowledged, setAcknowledged] = useState(false);
  return (
    <Dialog open onOpenChange={(nextOpen) => { if (!nextOpen) onClose(); }}>
      <DialogContent close={false} overlayClassName="z-[110]" className={`${panel} z-[110] sm:pb-12`}>
        <DialogTitle className="text-center text-2xl font-semibold leading-10 tracking-normal sm:text-[28px]">
          {localize("com_ai_access.pledge_title")}
        </DialogTitle>
        {onAccept && <p className="text-center text-xs leading-5 text-text-3">{localize("com_ai_access.pledge_hint")}</p>}
        <div className="mt-6 min-h-32 space-y-4 overflow-y-auto rounded-lg bg-fill-1 p-6 text-xs leading-6 sm:min-h-[min(316px,40dvh)]">
          <DialogDescription className="text-xs font-bold leading-6 text-danger">
            {localize(personalOnly ? "com_ai_access.pledge_risk" : "com_ai_access.pledge_risk_all")}
          </DialogDescription>
          <p>{localize("com_ai_access.pledge_statement")}</p>
          <p className="whitespace-pre-line font-bold">{localize("com_ai_access.pledge_terms")}</p>
          {onAccept && (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 pt-1">
              {signerName && <><dt>{localize("com_ai_access.pledge_signer")}</dt><dd>{signerName}</dd></>}
              <dt>{localize("com_ai_access.pledge_date")}</dt>
              <dd>{localize("com_ai_access.pledge_date_value", {
                date: new Date(), formatParams: { date: { year: "numeric", month: "long", day: "numeric" } },
              })}</dd>
            </dl>
          )}
        </div>
        <div className="mt-4 flex shrink-0 flex-wrap items-center justify-end gap-3 text-sm">
          {onAccept && (
            <label className="mr-auto flex items-center gap-3">
              <Checkbox className="size-[18px]" checked={acknowledged} onCheckedChange={(checked) => setAcknowledged(checked === true)} />
              {localize("com_ai_access.pledge_check")}
            </label>
          )}
          <Button color="default" variant="outlined" size="large" onClick={onClose}>
            {localize(onAccept ? "com_ui_cancel" : "com_ui_close")}
          </Button>
          {onAccept && (
            <Button color="primary" variant="solid" size="large" disabled={!acknowledged} onClick={onAccept}>
              {localize("com_ai_access.pledge_submit")}
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** "AI assistant access" dialog: install-instruction step + personal key step. */
export function PersonalTokenDialog({ open, onOpenChange }: PersonalTokenDialogProps) {
  const localize = useLocalize();
  const { user } = useAuthContext();
  const confirm = useConfirm();
  const { showToast } = useToastContext();
  const [status, setStatus] = useState<PersonalTokenStatus | null>(null);
  const [issued, setIssued] = useState<PersonalTokenIssued | null>(null);
  const [loading, setLoading] = useState(false);
  const [action, setAction] = useState<"issue" | "delete" | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [reload, setReload] = useState(0);
  const [actionFailed, setActionFailed] = useState(false);
  const [pledge, setPledge] = useState<"sign" | "view" | null>(null);
  // Inline pre-issue confirmation for administrator holders (AC-P17): the
  // acknowledge checkbox gates the actual issuance.
  const [adminConfirm, setAdminConfirm] = useState(false);
  const [adminAcknowledged, setAdminAcknowledged] = useState(false);
  // Origin the backend bakes into skill packs, kept only when it differs from
  // the browser's (admin-only diagnostic of a proxy chain hiding the address).
  const [packOrigin, setPackOrigin] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setStatus(null);
    setIssued(null);
    setLoadFailed(false);
    setActionFailed(false);
    setPledge(null);
    setAdminConfirm(false);
    setAdminAcknowledged(false);
    setPackOrigin(null);
    setLoading(true);
    getPersonalTokenStatusApi()
      .then((next) => { if (!cancelled) setStatus(next); })
      .catch(() => { if (!cancelled) setLoadFailed(true); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [open, reload]);

  const holderIsAdmin = Boolean(status?.holder_is_admin);
  useEffect(() => {
    if (!open || !holderIsAdmin) return;
    let cancelled = false;
    getPersonalTokenInstallPromptApi()
      .then((result) => {
        if (cancelled) return;
        const origin = new URL(result.skill_pack_url).origin;
        setPackOrigin(origin === window.location.origin ? null : origin);
      })
      // Diagnostics only: a failure must never disturb the dialog.
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [open, holderIsAdmin]);

  const token = status?.token;
  const unavailable = !status?.enabled;
  const busy = loading || action !== null;
  const urls = getPersonalTokenGuideUrls(window.location.origin);
  const installPrompt = localize("com_ai_access.install_prompt", urls);
  // The narrowed tenant policy wins over administrator facts, so the heavier
  // admin ceremony only applies while the scope is still the wide default.
  const adminWideScope = Boolean(status?.holder_is_admin) && status?.data_scope !== "personal_only";
  const scopeText = status?.data_scope === "personal_only"
    ? localize("com_ai_access.scope_own_only")
    : status?.holder_is_admin
      ? localize("com_ai_access.scope_admin_all")
      : localize("com_ai_access.scope_all");

  const doIssue = async () => {
    setAction("issue");
    setActionFailed(false);
    setAdminConfirm(false);
    setAdminAcknowledged(false);
    try {
      const next = await issuePersonalTokenApi();
      setIssued(next);
      // Keep only the masked item in status so the plaintext never lingers
      // outside the reveal dialog.
      const item = { ...next } as PersonalTokenItem & { plaintext?: string };
      delete item.plaintext;
      setStatus((previous) => previous ? { ...previous, token: item } : previous);
    } catch {
      setActionFailed(true);
    } finally {
      setAction(null);
    }
  };

  const handleIssue = async () => {
    if (busy || unavailable) return;
    if (token && !await confirm({
      title: localize("com_ai_access.regenerate"),
      description: localize("com_ai_access.regenerate_confirmation"),
      confirmText: localize("com_ai_access.regenerate"),
    })) return;
    setPledge("sign");
  };

  const handleAcceptPledge = async () => {
    if (!open || pledge !== "sign" || busy || unavailable) return;
    setPledge(null);
    if (adminWideScope) {
      setAdminConfirm(true);
      setAdminAcknowledged(false);
      return;
    }
    await doIssue();
  };

  const handleDelete = async () => {
    if (busy) return;
    if (!await confirm({
      title: localize("com_ai_access.delete"),
      description: localize("com_ai_access.delete_confirmation"),
      confirmText: localize("com_ai_access.delete"),
      variant: "destructive",
    })) return;
    setAction("delete");
    setActionFailed(false);
    try {
      await deletePersonalTokenApi();
      setIssued(null);
      setStatus((previous) => previous ? { ...previous, token: null } : previous);
      showToast({ message: localize("com_ai_access.deleted_toast"), status: "success" });
    } catch {
      setActionFailed(true);
    } finally {
      setAction(null);
    }
  };

  const handleCopy = async (value: string, doneMessage?: string) => {
    try {
      await copyText(value);
      showToast({ message: doneMessage ?? localize("com_ui_copied_to_clipboard"), status: "success" });
    } catch {
      showToast({ message: localize("com_ai_access.copy_failed"), status: "warning" });
    }
  };

  const handleOpenChange = (nextOpen: boolean) => {
    // While the reveal dialog is up, only it may close (defence in depth: the
    // top DismissableLayer already swallows Esc/overlay for the main dialog).
    if (!nextOpen && (action !== null || issued !== null)) return;
    if (!nextOpen) {
      setIssued(null);
      setStatus(null);
      setPledge(null);
      setAdminConfirm(false);
    }
    onOpenChange(nextOpen);
  };

  const statusKey = unavailable ? "disabled"
    : token?.revoked_at ? "revoked"
      : token?.is_valid ? "active" : "expired";

  return (
    <>
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent close={false} className={`${panel} ${token ? "sm:pb-16" : "sm:pb-12"}`}>
        <CloseButton onClose={() => handleOpenChange(false)} disabled={action !== null} />
        <DialogHeader className="mb-10 shrink-0 space-y-1 pr-8 text-left">
          <DialogTitle className={title}>{localize("com_ai_access.dialog_title")}</DialogTitle>
          <DialogDescription className="text-sm leading-5 text-[#5B647C] dark:text-text-3">
            {localize("com_ai_access.guide_description")}
          </DialogDescription>
        </DialogHeader>
        <div className="shrink-0">
          {status && adminWideScope && !unavailable ? (
            <p className="mb-4 rounded-lg bg-warning-tint px-3 py-2 text-body-sm text-warning">
              {localize("com_ai_access.admin_banner", { days: String(status.ttl_days) })}
            </p>
          ) : null}
          {packOrigin ? (
            <p className="mb-4 rounded-lg bg-warning-tint px-3 py-2 text-body-sm text-warning">
              {localize("com_ai_access.address_mismatch_admin", { packOrigin, browserOrigin: window.location.origin })}
            </p>
          ) : null}
          {status && unavailable ? (
            <p className="mb-4 rounded-lg bg-fill-1 px-3 py-2 text-body-sm text-text-2">
              {localize("com_ai_access.disabled_notice")}
            </p>
          ) : null}

          <div className="grid grid-cols-1 gap-6 sm:grid-cols-[64px_minmax(0,1fr)]">
            <GuideIcon step={1} />
            <section className="min-w-0">
              <h2 className="flex min-h-[22px] items-center gap-4 text-base font-medium leading-[22px]">
                <span className="min-w-[38px] text-sm font-semibold leading-[17px] text-primary">Step1.</span>
                {localize("com_ai_access.install_step")}
              </h2>
              <div className="mt-3.5 flex flex-wrap items-center justify-between gap-x-3 text-sm text-[#505970] dark:text-text-3">
                <p>{localize("com_ai_access.supported_note")}</p>
                <Button color="primary" variant="link" size="small" className="gap-1.5 px-0 font-medium [&_svg]:size-4" onClick={() => handleCopy(installPrompt)}>
                  <Outlined.Copy aria-hidden="true" />
                  {localize("com_ai_access.copy_all")}
                </Button>
              </div>
              <p className="mt-4 whitespace-pre-wrap rounded-lg border border-[#E5E5E5] px-[11px] py-[11px] text-xs leading-[17px] text-[#939393] dark:border-border-base dark:text-text-3 [overflow-wrap:anywhere]">
                {installPrompt}
              </p>
            </section>
            <GuideIcon step={2} />
            <section className="min-w-0" aria-busy={busy}>
              <h2 className="flex min-h-[22px] items-center gap-4 text-base font-medium leading-[22px]">
                <span className="min-w-[38px] text-sm font-semibold leading-[17px] text-primary">Step2.</span>
                {localize("com_ai_access.key_step")}
              </h2>
              <div className="mt-4 text-sm">
                {adminConfirm ? (
                  <div className="flex flex-1 flex-col gap-3 text-body text-text-3">
                    <p className="font-medium text-text-1">{localize("com_ai_access.admin_confirm_title")}</p>
                    <p>{localize("com_ai_access.admin_confirm_body", { days: String(status?.ttl_days ?? "") })}</p>
                    <label className="flex items-start gap-2 text-body-sm">
                      <Checkbox className="mt-1" checked={adminAcknowledged} onCheckedChange={(checked) => setAdminAcknowledged(checked === true)} />
                      {localize("com_ai_access.admin_confirm_check")}
                    </label>
                    <div className="mt-2 flex flex-wrap gap-3">
                      <Button color="default" variant="outlined" size="large" onClick={() => setAdminConfirm(false)}>
                        {localize("com_ui_cancel")}
                      </Button>
                      <Button color="primary" variant="solid" size="large" disabled={!adminAcknowledged || busy} loading={action === "issue"} onClick={() => void doIssue()}>
                        {localize("com_ai_access.admin_confirm_ok")}
                      </Button>
                    </div>
                  </div>
                ) : (
                <>
                <div className="space-y-3 leading-5 text-[#505970] dark:text-text-3" aria-live="polite">
                  {loading ? <p>{localize("com_ai_access.loading")}</p> : loadFailed ? (
                    <p>{localize("com_ai_access.load_failed")}</p>
                  ) : status && <p>{scopeText}</p>}
                  {token && (
                    <div className="flex min-h-10 flex-wrap items-center justify-around gap-x-3 gap-y-1 rounded bg-fill-1 px-3 py-1 text-text-1">
                      <span className="break-all" aria-label={localize("com_ai_access.key_label")}>{token.key_mask}</span>
                      {statusKey === "expired" || statusKey === "revoked" ? (
                        <span className="rounded bg-danger-tint px-2 text-xs text-danger">
                          {localize(`com_ai_access.status_${statusKey}`)}
                        </span>
                      ) : null}
                      <p>{localize("com_ai_access.expires_label")} <span className="text-text-3">{formatDate(token.expires_at)}</span></p>
                      <p>{localize("com_ai_access.last_used_label")} <span className="text-text-3">
                        {token.last_used_at ? formatDate(token.last_used_at) : localize("com_ai_access.never_used")}
                      </span></p>
                      <Button color="danger" variant="link" className="px-0" loading={action === "delete"} disabled={busy} onClick={handleDelete}>
                        <Outlined.Delete aria-hidden="true" />
                        {localize("com_ai_access.delete")}
                      </Button>
                    </div>
                  )}
                  {actionFailed ? <p role="alert" className="text-danger">{localize("com_ai_access.action_failed")}</p> : null}
                </div>
                <div className={`flex flex-wrap items-center gap-3 ${token ? "mt-6" : "mt-[30px]"}`}>
                  {loadFailed ? (
                    <Button color="default" variant="outlined" size="large" onClick={() => setReload((previous) => previous + 1)}>
                      {localize("com_ai_access.retry")}
                    </Button>
                  ) : (
                    <>
                      <Button color="primary" variant="solid" className="min-w-[104px] font-medium" size="large" loading={action === "issue"} disabled={busy || unavailable} onClick={handleIssue}>
                        {localize(token ? "com_ai_access.regenerate" : "com_ai_access.get_key")}
                      </Button>
                      {token && (
                        <Button color="default" variant="link" className="px-0 text-text-3" disabled={busy} onClick={() => setPledge("view")}>
                          {localize("com_ai_access.pledge_view")}
                        </Button>
                      )}
                    </>
                  )}
                </div>
                </>
                )}
              </div>
            </section>
          </div>
        </div>
      </DialogContent>
    </Dialog>
    {open && pledge ? (
      <SecurityPledgeDialog
        signerName={user?.name || user?.username}
        onClose={() => setPledge(null)}
        personalOnly={status?.data_scope === "personal_only"}
        onAccept={pledge === "sign" ? handleAcceptPledge : undefined}
      />
    ) : null}
    <TokenRevealDialog issued={issued} baseUrl={window.location.origin} onClose={() => setIssued(null)} onCopy={handleCopy} />
    </>
  );
}
