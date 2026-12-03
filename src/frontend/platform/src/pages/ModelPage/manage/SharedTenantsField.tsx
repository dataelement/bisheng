import { getTenantsApi } from "@/controllers/API/tenant";
import type { SharingPendingPlan } from "@/controllers/API/llm";
import type { Tenant } from "@/types/api/tenant";
import { displayTenantName } from "@/utils/tenantDisplayName";
import { Label } from "@/components/bs-ui/label";
import { Alert, Button, Checkbox, Input } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

const ROOT_TENANT_ID = 1;

/** Every active child tenant, read page by page. */
export async function loadActiveChildTenants(): Promise<Tenant[]> {
  const rows: Tenant[] = [];
  for (let page = 1; ; page++) {
    const res = await getTenantsApi({ page, page_size: 100, status: "active" });
    rows.push(...(res.data || []));
    if (!res.data?.length || rows.length >= res.total) break;
  }
  return rows.filter((row) => Number.isSafeInteger(row.id) && row.id > ROOT_TENANT_ID);
}

interface SharedTenantsFieldProps {
  value: number[];
  onChange: (value: number[]) => void;
  pendingPlan?: SharingPendingPlan | null;
  disabled?: boolean;
}

export function SharedTenantsField({ value, onChange, pendingPlan, disabled }: SharedTenantsFieldProps) {
  const { t } = useTranslation("model");
  const [keyword, setKeyword] = useState("");
  const query = useQuery({
    queryKey: ["model-sharing-active-children"],
    queryFn: loadActiveChildTenants,
    retry: false,
  });
  const tenants = useMemo(() => query.data ?? [], [query.data]);
  const selected = useMemo(() => new Set(value), [value]);
  const visible = useMemo(() => {
    const word = keyword.trim().toLowerCase();
    return word
      ? tenants.filter((row) => displayTenantName(row.tenant_name).toLowerCase().includes(word))
      : tenants;
  }, [tenants, keyword]);
  const selectedCount = tenants.filter((row) => selected.has(row.id)).length;

  const handleToggle = (id: number, checked: boolean) => {
    onChange(checked ? [...value.filter((item) => item !== id), id] : value.filter((item) => item !== id));
  };
  // Ids that are not offered (a disabled receiver) stay as they are.
  const offered = new Set(tenants.map((row) => row.id));
  const handleSelectAll = () => onChange([...value.filter((id) => !offered.has(id)), ...offered]);
  const handleClear = () => onChange(value.filter((id) => !offered.has(id)));

  return (
    <div className="mb-2 flex items-start gap-x-6">
      <Label className="bisheng-label pt-1">{t("model.shareToChildren", { ns: "bs" })}</Label>
      <div className="w-[28rem] max-w-full space-y-2">
        <div className="flex items-center gap-x-2">
          <span className="text-sm text-text-2" aria-live="polite">
            {t("model.sharedTenantsCount", { selected: selectedCount, total: tenants.length })}
          </span>
          <Button variant="link" size="small" disabled={disabled || !tenants.length} onClick={handleSelectAll}>
            {t("model.sharedTenantsSelectAll")}
          </Button>
          <Button variant="link" size="small" disabled={disabled || !selectedCount} onClick={handleClear}>
            {t("model.sharedTenantsClear")}
          </Button>
        </div>
        <div className="rounded-md border p-2">
          <Input
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
            placeholder={t("model.sharedTenantsSearch")}
            aria-label={t("model.sharedTenantsSearch")}
            className="mb-2 h-8"
          />
          <div className="max-h-60 space-y-2 overflow-auto px-1">
            {query.isError && (
              <Button variant="link" size="small" onClick={() => void query.refetch()}>
                {t("model.sharedTenantsLoadFailed")}
              </Button>
            )}
            {query.isSuccess && !visible.length && (
              <p className="text-sm text-text-3">{t("model.sharedTenantsEmpty")}</p>
            )}
            {visible.map((row) => (
              <label key={row.id} className="flex items-center gap-2 text-sm">
                <Checkbox
                  disabled={disabled}
                  checked={selected.has(row.id)}
                  onCheckedChange={(checked) => handleToggle(row.id, checked === true)}
                />
                {displayTenantName(row.tenant_name) || row.tenant_code}
              </label>
            ))}
          </div>
        </div>
        <p className="text-xs text-text-3">{t("model.sharedTenantsHint")}</p>
        {pendingPlan && <Alert type="warning" description={t("model.sharingPending", { id: pendingPlan.id, state: pendingPlan.state })} />}
      </div>
    </div>
  );
}
