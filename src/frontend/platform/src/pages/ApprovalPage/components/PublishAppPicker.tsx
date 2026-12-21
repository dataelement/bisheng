import { Select } from "@bisheng/ui";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { useSubjectSearch } from "@/components/bs-comp/selectComponent/useSubjectSearch";
import { getApprovalAppOptionsApi, type PublishAppOption } from "@/controllers/API/approval";
import { managementRequestScope } from "@/controllers/managementScope";
import { useTranslation } from "react-i18next";

interface PublishAppPickerProps {
  value: string[];
  names: string[];
  onChange: (ids: string[], names: string[]) => void;
}

export function PublishAppPicker({ value, names, onChange }: PublishAppPickerProps) {
  const { t } = useTranslation("bs");
  const selectLabels = useSelectLabels();
  const search = useSubjectSearch<PublishAppOption>({
    scopeKey: JSON.stringify(managementRequestScope()),
    retainRowsOnAppend: true,
    fetchPage: getApprovalAppOptionsApi,
  });
  const rows = search.tooLong ? [] : search.rows;
  const nameOf = new Map(value.map((id, index) => [id, names[index] ?? id]));
  const options = rows.map((app) => ({ value: app.id, label: `${app.name} (${app.slug})` }));
  // Saved apps stay visible and removable when the current page lacks them, deleted ones included.
  for (const [id, name] of nameOf) {
    if (!rows.some((app) => app.id === id)) options.push({ value: id, label: name });
  }
  const handleChange = (ids: string[]) =>
    onChange(ids, ids.map((id) => rows.find((app) => app.id === id)?.name ?? nameOf.get(id) ?? id));
  const emptyText = t(search.tooLong ? "subjectSearch.tooLong" : "approvalPage.noSelectableApps");
  return (
    <>
      <Select
        {...selectLabels}
        multiple
        showSearch
        filterOption={false}
        className="w-full"
        aria-label={t("approvalPage.searchApps")}
        placeholder={t("approvalPage.searchApps")}
        value={value}
        options={options}
        loading={search.loading && rows.length === 0}
        loadingMore={search.loadingMore}
        emptyText={emptyText}
        noMatchText={emptyText}
        onSearch={search.changeKeyword}
        onLoadMore={search.loadMore}
        onChange={(ids) => handleChange(ids.map(String))}
      />
      {(search.failed || search.loadMoreFailed) && (
        <p className="text-xs text-red-500 dark:text-red-400">
          {t("subjectSearch.failed")} <button type="button" className="underline" onClick={search.retry}>{t("subjectSearch.retry")}</button>
        </p>
      )}
    </>
  );
}
