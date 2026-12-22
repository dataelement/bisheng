import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Button } from "~/components/ui/Button";
import { useLocalize } from "~/hooks";
import {
  getQwBridge,
  QwenworkSignInError,
  renewDelayMs,
  RETRY_DELAY_MS,
  runQwenworkSignIn,
  safeRedirect,
  type SignInResult,
} from "./qwenworkSignIn";

type Phase = "working" | "failed" | "not_in_qwenwork";

function rememberLogin(result: SignInResult) {
  if (result.accessToken) {
    // Same bookkeeping as a password login (see DevLogin).
    localStorage.setItem("ws_token", result.accessToken);
    window.dispatchEvent(new CustomEvent("tokenUpdated", { detail: result.accessToken }));
  }
  localStorage.setItem("isLogin", "1");
}

/**
 * Landing page for the Qwen Office embedded app: sign in with the employee's
 * enterprise SSO session, wire the knowledge connector, then go on. While the
 * WebView stays resident, a timer renews both before they expire.
 */
export default function QwenworkSso() {
  const localize = useLocalize();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [phase, setPhase] = useState<Phase>("working");
  const renewTimer = useRef<number | null>(null);
  const apiBase = import.meta.env.BASE_URL;

  const signIn = useCallback(
    () =>
      runQwenworkSignIn({
        bridge: getQwBridge(),
        fetchImpl: fetch,
        apiBase,
        origin: window.location.origin,
      }),
    [apiBase],
  );

  const scheduleRenewal = useCallback(
    (delay: number | null) => {
      if (delay === null) return;
      if (renewTimer.current) window.clearTimeout(renewTimer.current);
      renewTimer.current = window.setTimeout(async () => {
        try {
          const result = await signIn();
          rememberLogin(result);
          // A connector failure retries soon; otherwise follow the lifetimes.
          scheduleRenewal(
            result.connectorError
              ? RETRY_DELAY_MS
              : renewDelayMs(result.sessionExpiresIn, result.connector?.expiresAt ?? null),
          );
        } catch {
          // Transient SSO or network trouble must not end renewal for the day.
          scheduleRenewal(RETRY_DELAY_MS);
        }
      }, delay);
    },
    [signIn],
  );

  const start = useCallback(async () => {
    setPhase("working");
    try {
      const result = await signIn();
      rememberLogin(result);
      scheduleRenewal(
        result.connectorError
          ? RETRY_DELAY_MS
          : renewDelayMs(result.sessionExpiresIn, result.connector?.expiresAt ?? null),
      );
      navigate(safeRedirect(searchParams.get("redirect")), { replace: true });
    } catch (error) {
      setPhase(
        error instanceof QwenworkSignInError && error.reason === "not_in_qwenwork"
          ? "not_in_qwenwork"
          : "failed",
      );
    }
  }, [navigate, scheduleRenewal, searchParams, signIn]);

  useEffect(() => {
    void start();
  }, [start]);

  useEffect(
    () => () => {
      if (renewTimer.current) window.clearTimeout(renewTimer.current);
    },
    [],
  );

  return (
    <div className="flex min-h-[var(--bs-vh,100vh)] items-center justify-center bg-background p-4">
      <div className="flex w-full max-w-sm flex-col items-center gap-4 text-center">
        {phase === "working" ? (
          <p className="text-sm text-text-secondary">{localize("com_qwenwork_sso.signing_in")}</p>
        ) : (
          <>
            <p className="text-sm text-text-primary">
              {localize(
                phase === "not_in_qwenwork"
                  ? "com_qwenwork_sso.not_in_qwenwork"
                  : "com_qwenwork_sso.failed",
              )}
            </p>
            <div className="flex gap-3">
              {phase === "failed" ? (
                <Button onClick={() => void start()}>{localize("com_qwenwork_sso.retry")}</Button>
              ) : null}
              <Button variant="outlined" onClick={() => navigate("/login", { replace: true })}>
                {localize("com_qwenwork_sso.manual_login")}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
