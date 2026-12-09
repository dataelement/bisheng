import { Input, Switch } from "@bisheng/ui";
import { Label } from "@/components/bs-ui/label";
import type { SharingPendingPlan } from "@/controllers/API/llm";
import { isNumberDraftWithinBounds } from "@/utils/fieldValidation";
import { useTranslation } from "react-i18next";
import { SharedTenantsField } from "./SharedTenantsField";

export interface ModelServiceSettingsProps {
  limitFlag: boolean;
  limit: number;
  onLimitFlagChange: (enabled: boolean) => void;
  onLimitChange: (limit: number) => void;
  showShareToggle: boolean;
  sharedChildIds: number[];
  onSharedChildIdsChange: (ids: number[]) => void;
  pendingPlan?: SharingPendingPlan | null;
  writable: boolean;
}

/** Optional provider settings: daily call limit and child-tenant sharing. */
export function ModelServiceSettings({
  limitFlag,
  limit,
  onLimitFlagChange,
  onLimitChange,
  showShareToggle,
  sharedChildIds,
  onSharedChildIdsChange,
  pendingPlan,
  writable,
}: ModelServiceSettingsProps) {
  const { t } = useTranslation(["bs", "model"]);
  return (
    <section className="mt-6 border-t pt-4">
      <h3 className="mb-3 text-sm font-medium">
        {t("model.serviceSettings", { ns: "model" })}
      </h3>
      <div className="mb-2">
        <div className="flex items-center gap-x-6">
          <Label className="bisheng-label">{t("model.dailyCallLimit")}</Label>
          <Switch checked={limitFlag} onCheckedChange={onLimitFlagChange} />
          <div
            className={`flex items-center gap-x-2 ${limitFlag ? "" : "invisible"}`}
          >
            <Input
              type="number"
              value={limit}
              onChange={(e) => {
                if (
                  !isNumberDraftWithinBounds(e.currentTarget.value, {
                    min: 1,
                  })
                )
                  return;
                onLimitChange(Number(e.target.value));
              }}
              className="w-24 h-8"
            ></Input>
            <span>{t("model.timesPerDay")}</span>
          </div>
        </div>
      </div>
      {showShareToggle && (
        <SharedTenantsField
          value={sharedChildIds}
          onChange={onSharedChildIdsChange}
          pendingPlan={pendingPlan}
          disabled={!writable}
        />
      )}
    </section>
  );
}
