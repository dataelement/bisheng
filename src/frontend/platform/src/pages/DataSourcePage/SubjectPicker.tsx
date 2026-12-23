import { PermissionSubjectTabs } from "@/components/bs-comp/permission/PermissionSubjectLayout";
import { SubjectSearchDepartment } from "@/components/bs-comp/permission/SubjectSearchDepartment";
import { SubjectSearchUser } from "@/components/bs-comp/permission/SubjectSearchUser";
import { SubjectSearchUserGroup } from "@/components/bs-comp/permission/SubjectSearchUserGroup";
import type { SelectedSubject, SubjectType } from "@/components/bs-comp/permission/types";
import type { RuleSubject } from "@/controllers/API/dataSource";
import { Button, Modal } from "@bisheng/ui";
import { useState } from "react";
import { useTranslation } from "react-i18next";

interface SubjectPickerProps {
  sourceId: string;
  value: RuleSubject[];
  onClose: () => void;
  onAdd: (subjects: RuleSubject[]) => void;
}

/** Adds people, departments and groups to a rule. */
export function SubjectPicker({ sourceId, value, onClose, onAdd }: SubjectPickerProps) {
  const { t } = useTranslation("dataSource");
  const { t: permission } = useTranslation("permission");
  const [tab, setTab] = useState<SubjectType>("user");
  const [selected, setSelected] = useState<SelectedSubject[]>([]);
  // Departments include their children unless this is turned off (AC-17).
  const [includeChildren, setIncludeChildren] = useState(true);
  const search = {
    value: selected,
    onChange: setSelected,
    resourceType: "data_source" as const,
    resourceId: sourceId,
    disabledIds: value.filter((item) => item.type === tab).map((item) => Number(item.id)),
  };
  const handleAdd = () =>
    onAdd(
      selected.map(({ type, id, name }) => ({ type, id, name, include_children: type === "department" && includeChildren })),
    );
  return (
    <Modal
      open
      size="large"
      title={t("chooseSubjects")}
      closeLabel={t("cancel")}
      onOpenChange={(open) => !open && onClose()}
      footer={
        <>
          <Button variant="outlined" color="default" onClick={onClose}>{t("cancel")}</Button>
          <Button disabled={!selected.length} onClick={handleAdd}>{t("addSubjects", { count: selected.length })}</Button>
        </>
      }
    >
      <div className="flex h-[56vh] min-h-0 flex-col gap-4 py-1">
        <PermissionSubjectTabs
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "user", label: permission("subject.user") },
            { value: "department", label: permission("subject.department") },
            { value: "user_group", label: permission("subject.userGroup") },
          ]}
        />
        <div className="min-h-0 flex-1 overflow-hidden">
          {tab === "user" && <SubjectSearchUser {...search} />}
          {tab === "department" && (
            <SubjectSearchDepartment {...search} includeChildren={includeChildren} onIncludeChildrenChange={setIncludeChildren} />
          )}
          {tab === "user_group" && <SubjectSearchUserGroup {...search} />}
        </div>
      </div>
    </Modal>
  );
}
