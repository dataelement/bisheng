import { locationContext } from "@/contexts/locationContext";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import type { ApprovalMatchConfig } from "@/controllers/API/approval";
import { Button, Input, Select } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useContext, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { CONDITION_FIELD_META, isConditionComplete } from "../approvalMetadata";
import { FIXED_ROLE_VALUES, selectableRoleValues } from "../approverSources";
import { ApproverUserPicker } from "./ApproverUserPicker";
import { PublishAppPicker } from "./PublishAppPicker";

const NONE = "__none__";

interface RouteConditionRowProps {
  condition: ApprovalMatchConfig;
  /** Position in the branch; numbers the labels from the second condition on. */
  index: number;
  /** Fields this row may switch to, its own included. */
  fields: string[];
  systemRoles: { value: string; label: string }[];
  /** Only a lone row may be "no condition" — a combination has nothing to leave empty. */
  allowNone: boolean;
  onChange: (condition: ApprovalMatchConfig) => void;
  onRemove?: () => void;
}

export function RouteConditionRow({ condition, index, fields, systemRoles, allowNone, onChange, onRemove }: RouteConditionRowProps) {
  const { t } = useTranslation("bs");
  const selectLabels = useSelectLabels();
  const { appConfig } = useContext(locationContext);
  const { field = "", value = "" } = condition;
  const fieldMeta = CONDITION_FIELD_META[field];
  const isRole = field === "applicant_role";
  const byList = field === "applicant_user" || field === "publish_app";
  const numbered = (label: string) => (index ? `${label} ${index + 1}` : label);
  const fieldLabel = (name: string) => t(CONDITION_FIELD_META[name]?.label ?? name, { defaultValue: name });

  // Fixed entries use i18n keys; system roles already carry their display name.
  const valueOptions = useMemo(() => {
    const translate = (items: { value: string; label: string }[]) =>
      items.map((item) => ({ value: item.value, label: t(item.label, { defaultValue: item.value }) }));
    if (!isRole) return translate(fieldMeta?.values ?? []);
    const selectable = selectableRoleValues(!!appConfig.multiTenantEnabled);
    const saved = FIXED_ROLE_VALUES.filter((role) => role.value === value && !selectable.some((option) => option.value === value));
    return [...translate([...selectable, ...saved]), ...systemRoles];
  }, [appConfig.multiTenantEnabled, fieldMeta, isRole, systemRoles, t, value]);

  const warning = field === "applicant_user" ? "approvalPage.selectUsersWarning"
    : field === "publish_app" ? "approvalPage.selectAppsWarning" : "approvalPage.conditionValueWarning";

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Select {...selectLabels} aria-label={numbered(t("approvalPage.matchConditionHint"))} value={field || NONE} className="min-w-0 flex-1"
          options={[
            ...(allowNone ? [{ value: NONE, label: t("approvalPage.noCondition") }] : []),
            ...fields.map((name) => ({ value: name, label: fieldLabel(name) })),
          ]}
          onChange={(next) => onChange(next == null || next === NONE ? {} : { field: String(next) })} />
        {field && !byList && (
          <>
            <span className="text-xs text-muted-foreground">=</span>
            {valueOptions.length > 0 ? (
              <Select {...selectLabels} aria-label={fieldLabel(field)} value={value || null} className="min-w-0 flex-1"
                // Roles may be many, so they are always searchable.
                showSearch={isRole || undefined} allowClear={!isRole}
                placeholder={t("approvalPage.pleaseSelect")} options={valueOptions}
                onChange={(next) => onChange({ field, value: String(next ?? "") })} />
            ) : (
              <Input value={value} onChange={(event) => onChange({ field, value: event.target.value })} placeholder={t("approvalPage.inputConditionValue")} />
            )}
          </>
        )}
        {onRemove && (
          <Button size="small" variant="text" color="default" type="button" aria-label={numbered(t("approvalPage.removeCondition"))} onClick={onRemove}>
            <Outlined.Delete size={14} />
          </Button>
        )}
      </div>
      {field === "applicant_user" && (
        <ApproverUserPicker value={condition.user_ids ?? []} names={condition.user_names ?? []}
          onChange={(ids, names) => onChange({ field, user_ids: ids, user_names: names })} />
      )}
      {field === "publish_app" && (
        <PublishAppPicker value={condition.app_ids ?? []} names={condition.app_names ?? []}
          onChange={(ids, names) => onChange({ field, app_ids: ids, app_names: names })} />
      )}
      {field && !isConditionComplete(condition) && (
        <p className="text-xs text-amber-500 dark:text-amber-400">{t(warning)}</p>
      )}
    </div>
  );
}
