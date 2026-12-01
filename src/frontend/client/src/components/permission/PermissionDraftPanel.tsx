import { Button, Radio, RadioGroup } from "@bisheng/ui";
import type { SubjectType } from "~/api/permission";
import { useLocalize } from "~/hooks";
import { PermissionEmptyState } from "./PermissionEmptyState";
import { PermissionDraftEditor, type PermissionDraftEditorCapabilities } from "./PermissionDraftEditor";
import { getPermissionDraftRowKey, type PermissionDraftRow } from "./usePermissionDraft";

const SUBJECT_TYPES: SubjectType[] = ["user", "department", "user_group"];

interface PermissionDraftPanelProps {
  value: PermissionDraftRow[];
  onChange: (rows: PermissionDraftRow[]) => void;
  capabilities: PermissionDraftEditorCapabilities;
  activeSubjectType: SubjectType;
  onActiveSubjectTypeChange: (type: SubjectType) => void;
  onAddAuthorization: () => void;
  canAddAuthorization?: boolean;
}

export function PermissionDraftPanel({
  value,
  onChange,
  capabilities,
  activeSubjectType,
  onActiveSubjectTypeChange,
  onAddAuthorization,
  canAddAuthorization = true,
}: PermissionDraftPanelProps) {
  const localize = useLocalize();
  const visibleRows = value.filter((row) => row.subjectType === activeSubjectType);

  const handleVisibleRowsChange = (nextVisibleRows: PermissionDraftRow[]) => {
    const visibleKeys = new Set(visibleRows.map(getPermissionDraftRowKey));
    onChange([
      ...value.filter((row) => !visibleKeys.has(getPermissionDraftRowKey(row))),
      ...nextVisibleRows,
    ]);
  };

  return (
    <div className="space-y-2" data-testid="authorization-list">
      <div className="text-body font-medium text-text-1">
        {localize("com_unified_permission.authorization")}
      </div>
      <div className="flex items-center justify-between gap-3">
        <RadioGroup
          variant="button"
          value={activeSubjectType}
          aria-label={localize("com_unified_permission.authorization")}
          onValueChange={(value) =>
            onActiveSubjectTypeChange(value as SubjectType)
          }
        >
          {SUBJECT_TYPES.map((type) => (
            <Radio key={type} value={type}>
              {localize(`com_permission.subject_${type}`)}
            </Radio>
          ))}
        </RadioGroup>
        {canAddAuthorization && (
          <Button
            type="button"
            color="primary"
            variant="filled"
            size="small"
            className="h-7 px-3"
            onClick={onAddAuthorization}
          >
            {localize("com_unified_permission.add_authorization")}
          </Button>
        )}
      </div>
      {/* `max-h` rather than a fixed `h`: a fresh space has one row, and a
          reserved 400px box left ~350px of blank between the roster and the
          next section. With many rows the cap still keeps the page from
          growing without bound. */}
      <div
        className="max-h-[400px] overflow-y-auto rounded-xl bg-white pl-2"
        data-testid="authorization-list-body"
      >
        {visibleRows.length === 0 ? (
          <PermissionEmptyState
            message={localize("com_unified_permission.authorization_empty")}
          />
        ) : (
          <PermissionDraftEditor
            value={visibleRows}
            onChange={handleVisibleRowsChange}
            capabilities={capabilities}
          />
        )}
      </div>
    </div>
  );
}
