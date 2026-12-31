import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import type { AuditDepartment, AuditDepartmentChange, AuditMode } from "@/types/dshModelAudit";
import { Button, Input, Select, Tooltip, TooltipProvider } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useEffect, useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { previewDepartmentMode } from "./auditPolicyPreview";
import { useAuditDepartmentTree } from "./useAuditDepartmentTree";

interface DepartmentAuditSettingsProps {
  tenantId: number;
  version: number;
  rootMode: AuditMode;
  savedRootMode: AuditMode;
  contentAvailable: boolean;
  canConfigure: boolean;
  busy: boolean;
  stale: boolean;
  changes: Record<number, AuditDepartmentChange>;
  onRootChange: (mode: AuditMode) => void;
  onChange: (department: AuditDepartment, mode: AuditDepartmentChange["mode"]) => void;
  onStale: () => void;
}

export function DepartmentAuditSettings({
  tenantId, version, rootMode, savedRootMode, contentAvailable, canConfigure, busy, stale,
  changes, onRootChange, onChange, onStale,
}: DepartmentAuditSettingsProps) {
  const { t } = useTranslation();
  const key = "dsh.modelAuditView.departments.";
  const labels = useSelectLabels();
  const id = useId();
  const [expanded, setExpanded] = useState(new Set<string>());
  const [search, setSearch] = useState("");
  const [keyword, setKeyword] = useState("");
  const { branches, nodes, load, cancelSearch } = useAuditDepartmentTree(tenantId, version, onStale);
  const pending = rootMode !== savedRootMode || Object.keys(changes).length > 0;
  useEffect(() => {
    const timer = window.setTimeout(() => setKeyword(search.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [search]);
  useEffect(() => {
    if (keyword) void load(undefined, undefined, keyword);
    return cancelSearch;
  }, [keyword, load, cancelSearch]);
  function toggle(nodeId: string) {
    setExpanded((old) => {
      const next = new Set(old);
      if (next.has(nodeId)) next.delete(nodeId); else next.add(nodeId);
      return next;
    });
    if (!expanded.has(nodeId) && !branches[nodeId]) void load(nodeId === "root" ? undefined : Number(nodeId));
  }
  function hint(label: string, content: string) {
    return <Tooltip content={content}><span tabIndex={0} className="inline-flex cursor-help items-center gap-1">
      {label}<Outlined.Question aria-hidden className="size-3.5 text-muted-foreground" />
    </span></Tooltip>;
  }
  function modeControl(node?: AuditDepartment) {
    const configured = node ? changes[node.department_id]?.mode ?? node.configured_mode : rootMode;
    const preview = node ? previewDepartmentMode(node, nodes, changes, rootMode, savedRootMode) : rootMode;
    const disabled = !canConfigure || busy || stale || (!!node && (rootMode === "OFF" ||
      (Object.keys(changes).length >= 100 && !changes[node.department_id])));
    const options = (["OFF", "METADATA", "CONTENT"] as const).map((mode) => ({
      value: mode, label: mode === "OFF" ? t(key + (node ? "stop" : "stopAll")) : t("dsh.modelAuditView.modes." + mode),
      disabled: mode === "CONTENT" && !contentAvailable,
    }));
    const modeLabel = preview ? preview === "OFF" ? t(key + (node ? "stop" : "stopAll"))
      : t("dsh.modelAuditView.modes." + preview) : t(key + "inherit");
    return <Tooltip content={preview ? t(key + (!node && preview === "OFF" ? "detailStopAll" : "detail" + preview)) : t(key + "previewUnknown")}>
      <span className="flex shrink-0 flex-col items-end gap-1">
        <Select {...labels} panelClassName="min-w-40" value={configured} disabled={disabled}
          aria-label={node ? `${node.name} · ${t(key + "configured")}` : t("dsh.modelAuditView.mode")}
          options={node ? [{ value: "INHERIT", label: t(key + "inherit") }, ...options] : options}
          trigger={<Button type="button" variant="outlined" color="default" className="department-dropdown" disabled={disabled}>
            <span className="department-mode" data-mode={preview}>{modeLabel}</span>
            <Outlined.Down aria-hidden className="size-3.5 text-muted-foreground" />
          </Button>}
          onChange={(value) => {
            if (value === null) return;
            if (node) onChange(node, value as AuditDepartmentChange["mode"]);
            else onRootChange(value as AuditMode);
          }} />
        {node && changes[node.department_id] && <span className="text-xs text-muted-foreground">{t(key + "unsaved")}</span>}
      </span>
    </Tooltip>;
  }
  function branch(parent: string, depth: number, searching = false): ReactNode {
    const current = branches[searching ? "search" : parent];
    if (!current) return null;
    return <>
      {current.items.map((node) => renderNode(node, depth, searching))}
      {current.loading && <li><LoadingState label={t("dsh.loading")} /></li>}
      {current.failed && <li className="flex items-center gap-2 py-2">
        <p role="alert" className="text-sm text-destructive">{t(key + "loadError")}</p>
        <Button type="button" variant="text" color="default" disabled={busy}
          onClick={() => void load(searching || parent === "root" ? undefined : Number(parent), current.cursor ?? undefined, searching ? keyword : undefined)}>
          {t("dsh.refresh")}
        </Button>
      </li>}
      {!current.loading && !current.failed && current.items.length === 0 && <li className="py-3 text-sm text-muted-foreground" role="status">{t(key + "empty")}</li>}
      {!current.loading && !current.failed && current.cursor && <li>
        <Button type="button" variant="text" color="default" disabled={busy}
          onClick={() => void load(searching || parent === "root" ? undefined : Number(parent), current.cursor!, searching ? keyword : undefined)}>
          {t(key + "loadMore")}
        </Button>
      </li>}
    </>;
  }
  function renderNode(node: AuditDepartment, depth: number, searching: boolean): ReactNode {
    const nodeId = String(node.department_id);
    const open = expanded.has(nodeId);
    const configured = changes[node.department_id]?.mode ?? node.configured_mode;
    const source = configured === "INHERIT" ? t(key + "from", {
      name: node.path[node.path.length - 2]?.name ?? t(key + "company"),
    }) : t(key + "independent");
    const title = <span className="department-title">
      <span className="department-name"><Outlined.City aria-hidden className="size-4 shrink-0 text-muted-foreground" />
        <span className="truncate font-medium" title={node.name}>{node.name}</span></span>
      <span className="department-source text-xs text-muted-foreground" title={searching ? node.path.map((part) => part.name).join(" / ") : source}>
        {searching ? node.path.map((part) => part.name).join(" / ") : source}
      </span>
    </span>;
    return <li key={nodeId}>
      <div className="department-line" data-testid={`audit-department-${nodeId}`} style={{ paddingInlineStart: `min(${depth * 22}px, 18%)` }}>
        {node.has_children && !searching ? <Button type="button" variant="text" color="default" className="department-branch"
          aria-expanded={open} aria-controls={`${id}-${nodeId}`} aria-label={`${t(key + (open ? "collapse" : "expand"))} ${node.name}`}
          disabled={busy} onClick={() => toggle(nodeId)}>
          {open ? <Outlined.Down aria-hidden className="size-3.5 shrink-0" /> : <Outlined.Right aria-hidden className="size-3.5 shrink-0" />}{title}
        </Button> : <div className="department-title department-leaf">{title}</div>}
        {modeControl(node)}
      </div>
      {node.has_children && open && !searching && <ul id={`${id}-${nodeId}`}>{branch(nodeId, depth + 1)}</ul>}
    </li>;
  }
  const openRoot = !!keyword || expanded.has("root");
  return <TooltipProvider>
    <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-medium">{hint(t(key + "title"), t("dsh.modelAuditView.collectionHint"))}</h3>
      <Input type="search" className="w-48 max-w-full" value={search} maxLength={128} disabled={busy}
        aria-label={t(key + "search")} placeholder={t(key + "search")} onChange={(event) => setSearch(event.target.value)} />
    </div>
    <div className="department-heading text-xs text-muted-foreground">
      {hint(t(key + "organization"), t(key + "rules"))}
      {hint(t(key + (pending ? "preview" : "effective")), t("dsh.modelAuditView.modeHint"))}
    </div>
    <ul>
      <li>
        <div className="department-line">
          <Button type="button" variant="text" color="default" className="department-branch" disabled={busy || !!keyword}
            aria-expanded={openRoot} aria-controls={`${id}-root`} aria-label={`${t(key + (openRoot ? "collapse" : "expand"))} ${t(key + "company")}`}
            onClick={() => toggle("root")}>
            {openRoot ? <Outlined.Down aria-hidden className="size-3.5 shrink-0" /> : <Outlined.Right aria-hidden className="size-3.5 shrink-0" />}
            <span className="department-title"><span className="department-name"><Outlined.City aria-hidden className="size-4 shrink-0 text-muted-foreground" />
              <span className="font-medium">{t(key + "company")}</span></span>
              <span className="department-source text-xs text-muted-foreground">{t(key + "enterprise")}</span>
            </span>
          </Button>
          {modeControl()}
        </div>
        {openRoot && <ul id={`${id}-root`}>{branch("root", 1, !!keyword)}</ul>}
      </li>
    </ul>
  </TooltipProvider>;
}
