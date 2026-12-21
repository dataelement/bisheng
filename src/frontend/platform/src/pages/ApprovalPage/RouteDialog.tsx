import { Button, Input, Select } from '@bisheng/ui';
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Outlined } from "bisheng-icons";

import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";

import { type ApprovalFlowItem, type ApprovalMatchConfig, type ApprovalRouteItem } from "@/controllers/API/approval";
import { getRolesApi } from "@/controllers/API/user";
import { Fragment, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { isConditionComplete, limitsExemption, normalizeApprovalRoles, splitConditions } from "./approvalMetadata";
import { RouteConditionRow } from "./components/RouteConditionRow";

interface RouteDialogProps {
  open: boolean;
  initial: Partial<ApprovalRouteItem>;
  flows: ApprovalFlowItem[];
  conditionFields: string[];
  /** A pass route must limit the exemption: apps, accounts, or a role other than regular user. */
  passRequiresCondition?: boolean;
  onClose: () => void;
  onConfirm: (data: {
    route_name: string;
    route_type: string;
    flow_definition_id: number | null;
    match_config: ApprovalMatchConfig;
  }) => void;
}

/** The dialog always shows one row; an empty one means "no condition". */
function conditionRows(route: Partial<ApprovalRouteItem>): ApprovalMatchConfig[] {
  const conditions = splitConditions(route.match_config);
  return conditions.length ? conditions : [{}];
}

export function RouteDialog({ open, initial, flows, conditionFields, passRequiresCondition = false, onClose, onConfirm }: RouteDialogProps) {
  const [name, setName] = useState(initial.route_name ?? "");
  const [type, setType] = useState(initial.route_type ?? "flow");
  const [flowId, setFlowId] = useState(initial.flow_definition_id ? String(initial.flow_definition_id) : "");
  const [conditions, setConditions] = useState(() => conditionRows(initial));
  const [systemRoles, setSystemRoles] = useState<{ value: string; label: string }[]>([]);

  const dialogSnapshot = useRef(initial);
  dialogSnapshot.current = initial;
  useEffect(() => {
    if (open) {
      const initial = dialogSnapshot.current;
      setName(initial.route_name ?? "");
      setType(initial.route_type ?? "flow");
      setFlowId(initial.flow_definition_id ? String(initial.flow_definition_id) : "");
      setConditions(conditionRows(initial));
      // Load system roles for applicant_role condition values
      getRolesApi("")
        .then((res) => {
          const list = normalizeApprovalRoles(res);
          setSystemRoles(
            list.map((r) => ({
              value: `role_${r.id}`,
              label: r.role_name,
            })),
          );
        })
        .catch(() => setSystemRoles([]));
    }
  }, [open]);

  const { t } = useTranslation("bs");
  const selectLabels = useSelectLabels();
  const selected = conditions.filter((condition) => condition.field);
  const incomplete = selected.some((condition) => !isConditionComplete(condition));
  const passNeedsCondition = passRequiresCondition && type === "pass" && !selected.some(limitsExemption);
  const unusedFields = conditionFields.filter((field) => field && !selected.some((condition) => condition.field === field));
  const combined = conditions.length > 1;

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{initial.id ? t("approvalPage.editRoute") : t("approvalPage.addRoute")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-2">
          <label className="block text-sm text-muted-foreground">
            {t("approvalPage.routeNameLabel")}
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={t("subjectSearch.routeExample")} className={"mt-1 block w-full"} />
          </label>

          {/* Condition */}
          <div className="rounded-lg border border-border bg-gray-50 dark:bg-gray-50/[0.06] p-3 space-y-3">
            <div className="text-xs font-medium text-muted-foreground">{t("approvalPage.matchConditionHint")}</div>
            {combined && <div className="text-xs text-muted-foreground">{t("approvalPage.allConditionsHint")}</div>}
            {conditions.map((condition, index) => (
              <Fragment key={index}>
                {index > 0 && <div className="text-xs text-muted-foreground">{t("approvalPage.conditionAnd")}</div>}
                <RouteConditionRow
                  condition={condition}
                  index={index}
                  fields={conditionFields.filter((field) => field === condition.field || unusedFields.includes(field))}
                  systemRoles={systemRoles}
                  allowNone={!combined}
                  onChange={(next) => setConditions((prev) => prev.map((item, i) => (i === index ? next : item)))}
                  onRemove={combined ? () => setConditions((prev) => prev.filter((_, i) => i !== index)) : undefined}
                />
              </Fragment>
            ))}
            {selected.length > 0 && unusedFields.length > 0 && (
              <Button size="small" variant="text" color="primary" type="button"
                onClick={() => setConditions((prev) => [...prev, { field: unusedFields[0] }])}>
                <Outlined.Plus size={12} /> {t("approvalPage.addCondition")}
              </Button>
            )}
          </div>

          {/* Route type */}
          <label className="block text-sm text-muted-foreground">
            {t("approvalPage.routeTypeLabel")}
            <Select {...selectLabels} aria-label={t("approvalPage.routeTypeLabel")} value={type} className="mt-1"
              options={[{ value: 'pass', label: t("approvalPage.routeTypePassFull") }, { value: 'flow', label: t("approvalPage.routeTypeFlowFull") }]}
              onChange={value => setType(String(value ?? 'flow'))} />
          </label>
          {passNeedsCondition && <p className="text-xs text-red-500 dark:text-red-400">{t("approvalPage.routeTypePassNeedsCondition")}</p>}
          {type === "flow" && (
            <label className="block text-sm text-muted-foreground">
              {t("approvalPage.bindFlow")}
              <Select {...selectLabels} aria-label={t("approvalPage.bindFlow")} value={flowId || null} className="mt-1" allowClear
                status={!flowId ? 'error' : 'default'} placeholder={t("approvalPage.selectFlow")}
                options={flows.filter(flow => flow.id != null).map(flow => ({ value: String(flow.id), label: flow.flow_name || flow.flow_code || '' }))}
                onChange={value => setFlowId(String(value ?? ''))} />
              {!flowId && (
                <p className="mt-1 text-xs text-red-500 dark:text-red-400">{t("approvalPage.flowRequiredHint")}</p>
              )}
            </label>
          )}
        </div>
        <DialogFooter>
          <Button size="medium" variant="outlined" type="button" onClick={onClose} color="default">
            {t("approvalPage.cancel")}
          </Button>
          <Button size="medium" variant="solid" type="button" disabled={!name.trim() || (type === "flow" && !flowId) || incomplete || passNeedsCondition} onClick={() =>
              onConfirm({
                route_name: name.trim(),
                route_type: type,
                flow_definition_id: type === "flow" && flowId ? Number(flowId) : null,
                match_config: selected.length > 1 ? { field: "all_of", conditions: selected } : (selected[0] ?? {}),
              })
            } color="primary">
            {t("approvalPage.save")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
