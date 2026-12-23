import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { useBlocker } from "react-router-dom";

/** The table, the tab and the page are all in the address, so one blocker covers every way out. */
export function useLeaveGuard(changes: number) {
  const { t } = useTranslation("dataSource");
  const dirty = changes > 0;
  const blocker = useBlocker(dirty);
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    let leaving = false;
    bsConfirm({
      variant: "default",
      title: t("leaveTitle"),
      desc: t("leaveDesc", { count: changes }),
      okTxt: t("discard"),
      onOk: (next) => {
        leaving = true;
        next();
        blocker.proceed();
      },
      onClose: () => !leaving && blocker.reset(),
    });
    // Ask once per attempt, whatever else changes meanwhile.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [blocker.state]);
  useEffect(() => {
    if (!dirty) return;
    const handleUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", handleUnload);
    return () => window.removeEventListener("beforeunload", handleUnload);
  }, [dirty]);
}
