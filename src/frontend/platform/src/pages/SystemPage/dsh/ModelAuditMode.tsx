import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Alert, Button } from "@bisheng/ui";
import { getAuditMode, saveAuditMode } from "@/controllers/API/dshModelAudit";
import type { AuditDepartment, AuditDepartmentChange, AuditMode, AuditModeSnapshot } from "@/types/dshModelAudit";
import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { DepartmentAuditSettings } from "./DepartmentAuditSettings";
import "./ModelAuditMode.css";

interface ModelAuditModeProps { tenantId?: number; canConfigure: boolean; }
export function ModelAuditMode(props: ModelAuditModeProps) {
  return <AuditModeEditor key={props.tenantId ?? "current"} {...props} />;
}
function AuditModeEditor({ tenantId, canConfigure }: ModelAuditModeProps) {
  const { t } = useTranslation();
  const key = "dsh.modelAuditView.departments.";
  const [snapshot, setSnapshot] = useState<AuditModeSnapshot | null>(null);
  const [selected, setSelected] = useState<AuditMode>("OFF");
  const [changes, setChanges] = useState<Record<number, AuditDepartmentChange>>({});
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  const [saved, setSaved] = useState(false);
  const [revision, setRevision] = useState(0);
  const [stale, setStale] = useState(false);
  const handleStale = useCallback(() => setStale(true), []);
  const canCaptureContent = snapshot?.content_available === true;
  const changedMode = !!snapshot && selected !== snapshot.mode;
  const departmentChanges = Object.values(changes);
  const dirty = changedMode || departmentChanges.length > 0;
  useEffect(() => {
    const controller = new AbortController();
    setSnapshot(null);
    setFailed(false);
    setChanges({});
    setStale(false);
    getAuditMode(tenantId, controller.signal).then((value) => {
      if (!controller.signal.aborted) { setSnapshot(value); setSelected(value.mode); }
    }).catch(() => {
      if (controller.signal.aborted) return;
      setFailed(true);
      setSaveFailed(false);
    });
    return () => controller.abort();
  }, [tenantId, revision]);
  async function handleSave() {
    if (!canConfigure || !tenantId || !snapshot || busy || stale || !dirty ||
      (changedMode && selected === "CONTENT" && !canCaptureContent)) return;
    setBusy(true);
    setSaveFailed(false);
    setSaved(false);
    try {
      const result = departmentChanges.length
        ? await saveAuditMode(tenantId, snapshot, changedMode ? selected : undefined, departmentChanges)
        : await saveAuditMode(tenantId, snapshot, selected);
      setSnapshot(result);
      setSelected(result.mode);
      setChanges({});
      setSaved(true);
    } catch {
      setSaveFailed(true);
      setRevision((old) => old + 1);
    } finally { setBusy(false); }
  }
  function handleDepartmentChange(department: AuditDepartment, mode: AuditDepartmentChange["mode"]) {
    setSaved(false);
    setSaveFailed(false);
    setChanges((old) => {
      const next = { ...old };
      if (mode === department.configured_mode) delete next[department.department_id];
      else next[department.department_id] = { department_id: department.department_id, mode };
      return next;
    });
  }
  return <section className="dsh-audit-policy min-w-0 space-y-3 rounded-xl bg-muted/30 p-4">
    {!snapshot && <h3 className="text-sm font-medium">{t(key + "title")}</h3>}
    {!snapshot && !failed && <LoadingState label={t("dsh.loading")} />}
    {snapshot && tenantId && <DepartmentAuditSettings key={`${tenantId}:${snapshot.version}`}
      tenantId={tenantId} version={snapshot.version} rootMode={selected} savedRootMode={snapshot.mode}
      contentAvailable={canCaptureContent} canConfigure={canConfigure} busy={busy} stale={stale} changes={changes}
      onRootChange={(mode) => { setSelected(mode); setSaved(false); setSaveFailed(false); }} onChange={handleDepartmentChange} onStale={handleStale} />}
    {snapshot && selected === "OFF" && <p role="status" className="text-xs text-muted-foreground">
      {t(key + (snapshot.mode === "OFF" ? "rootOff" : "rootWillStop"))}
    </p>}
    {snapshot && !canCaptureContent && <Alert live type="warning" description={t(
      snapshot.content_available === undefined ? "dsh.modelAuditView.contentReadinessUnknown"
        : snapshot.mode === "CONTENT" ? "dsh.modelAuditView.contentKeyLost" : "dsh.modelAuditView.contentKeyMissing",
    )} />}
    {failed && <p role="alert" className="text-sm text-destructive">{t("dsh.modelAuditView.loadError")}</p>}
    {saveFailed && snapshot && !dirty && <p role="alert" className="text-sm text-destructive">{t("dsh.modelAuditView.saveError")}</p>}
    {stale && <Alert live type="warning" description={t(key + "stale")} />}
    {(stale || failed) && <Button type="button" variant="outlined" color="default" disabled={busy}
      onClick={() => setRevision((old) => old + 1)}>{t(key + "reload")}</Button>}
    {!canConfigure && <p className="text-xs text-muted-foreground">{t(key + "readOnly")}</p>}
    {canConfigure && <div className="flex flex-wrap items-center gap-2 pt-2">
      <Button type="button" size="small" disabled={!tenantId || !snapshot || busy || !dirty || stale ||
        (changedMode && selected === "CONTENT" && !canCaptureContent)} onClick={handleSave}>{t("dsh.save")}</Button>
      {dirty && <Button type="button" variant="text" color="default" size="small" disabled={busy} onClick={() => {
        if (snapshot) setSelected(snapshot.mode);
        setChanges({});
        setSaved(false);
      }}>{t(key + "discard")}</Button>}
      {dirty && <span role="status" className="text-xs text-muted-foreground">{t(key + "pending", { count: departmentChanges.length + (changedMode ? 1 : 0) })}</span>}
      {saved && !dirty && <span role="status" className="text-xs text-muted-foreground">{t(key + "saved")}</span>}
    </div>}
  </section>;
}
