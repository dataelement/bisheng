import { NotificationSeverity } from "~/common";
import { Skeleton } from "@bisheng/ui";
import { useLocalize } from "~/hooks";
import { useAuthContext } from "~/hooks/AuthContext";
import { useGetBsConfig } from "~/hooks/queries/data-provider";
import { useGetWorkbenchModelsQuery } from "~/hooks/queries/queries";
import { readUserModel, resolveChatModel, type ChatModelOption } from "~/hooks/useChatModelResolution";
import { newChatDefaults, pinUpdate, tenantDefaultId, unavailableCopy, usableChatModels, useDefaultModel } from "~/hooks/useDefaultModel";
import { useToastContext } from "~/Providers";
import type { ModelPricingHint } from "~/types/chat";
import { modelRatioText } from "~/components/Chat/AiModelSelect";
import { SettingSelect } from "./SettingSelect";

const LAST = "__last__";

const modelName = (model: ChatModelOption | null | undefined) => model?.displayName || model?.name || "";

/**
 * Settings row: which model new conversations start with. The selected item is the
 * setting in effect; picking the company default follows the company (nothing is
 * stored), so a later company change still applies.
 */
export function DefaultModelSetting() {
    const localize = useLocalize();
    const { user } = useAuthContext();
    const { showToast } = useToastContext();
    const { data: bsConfig, isError: listFailed, dataUpdatedAt } = useGetBsConfig();
    const workbenchQuery = useGetWorkbenchModelsQuery();
    const { data: workbenchCfg } = workbenchQuery;
    const { settingsState: state, settled, save, saving, withdrawn } = useDefaultModel(dataUpdatedAt ?? 0);
    // Never hand a blank id to the select (shared frontend rule). The same models a new chat
    // may start on: not withdrawn, and confirmed by the workbench config if the list is stale.
    const confirmed = listFailed ? (workbenchCfg as { models?: { id: string | number }[] } | undefined)?.models : null;
    const models = usableChatModels(
        ((bsConfig?.models || []) as ChatModelOption[]).filter((model) => model?.id != null && String(model.id) !== ""),
        state,
        confirmed,
        withdrawn,
    );
    if (settled && !state) return null;
    if (workbenchQuery.isLoading || (!settled && !listFailed)) {
        return (
            <div className="flex items-center justify-between gap-4">
                <span className="text-body text-text-1">
                    {localize("defaultModel.title")}
                </span>
                <div className="w-[320px] shrink-0" role="progressbar" aria-label={localize("com_ui_loading")}>
                    <Skeleton width="100%" height={32} radius={6} />
                </div>
            </div>
        );
    }
    if (!state || !bsConfig?.models) return null;

    const byId = (id: string | null) => models.find((model) => String(model.id) === id);
    const visibleTenantId = tenantDefaultId(state);
    const tenantId = byId(visibleTenantId) ? visibleTenantId : null;
    const resolved = resolveChatModel({
        models,
        mode: "daily",
        userSavedId: user?.id ? readUserModel(String(user.id), "daily") : null,
        ...newChatDefaults(state),
    }).target;

    const pinned = state.personal.mode === "model" ? String(state.personal.model_id) : null;
    const missingPin = pinned !== null && !byId(pinned);
    const value = pinned ?? (state.personal.mode === null && tenantId ? tenantId : LAST);
    // Unset and no usable company default: shows as "Not set", and nothing is stored.
    const implicitLast = state.personal.mode === null && !tenantId;
    // "Not set" spells out what it means only where it is the shown value.
    const lastLabel = implicitLast && resolved
        ? localize("defaultModel.followLastCurrent", { name: modelName(resolved) })
        : localize(value === LAST ? "defaultModel.followLastSelected" : "defaultModel.followLast");
    const options = [
        { value: LAST, label: lastLabel },
        ...models.map((model) => ({
            value: String(model.id),
            // Same "name · ratio" as the chat picker; 1.00x already marks the base model.
            label:
                [
                    modelName(model),
                    modelRatioText((model as { pricing_hint?: ModelPricingHint }).pricing_hint, localize("modelPicker.ratioFree")),
                ].filter(Boolean).join(" · ") + (String(model.id) === tenantId ? localize("defaultModel.companySuffix") : ""),
        })),
        // A pinned model the employee can no longer see stays selected, but cannot be picked again.
        ...(missingPin
            ? [{
                value: pinned,
                label: state.personal.display_name
                    ? localize("defaultModel.unavailableNamedOption", { name: state.personal.display_name })
                    : localize("defaultModel.unavailableOption"),
                disabled: true,
            }]
            : []),
    ];
    const unavailable = unavailableCopy(state, modelName(resolved));
    const reason = visibleTenantId ? "defaultModel.reasonMissing"
        : state.tenant.model_id == null ? "defaultModel.reasonUnset" : "defaultModel.reasonHidden";

    const handleChange = (next: string) => {
        if (saving) return;
        // Compare settings, not labels: "Not set" shown while nothing is stored still stores an
        // explicit "Not set", and the company-default item still means "follow the company"
        // when the employee had pinned that same model.
        const update = next === LAST ? ({ mode: "last" } as const) : pinUpdate(state, next);
        const unchanged =
            update.mode === state.personal.mode &&
            (update.mode !== "model" || update.model_id === state.personal.model_id);
        if (unchanged) return;
        save({ ...update, version: state.personal.version ?? 0 }).then(
            () => showToast?.({ message: localize("defaultModel.saved"), severity: NotificationSeverity.SUCCESS }),
            // The select reads the cached state, so a failed save shows the previous value again.
            () => showToast?.({ message: localize("defaultModel.saveFailed"), severity: NotificationSeverity.ERROR }),
        );
    };

    return (
        <div className="flex flex-col gap-1">
            <div className="flex items-center justify-between gap-4">
                <span className="text-body text-text-1">{localize("defaultModel.title")}</span>
                <div className="w-[320px] shrink-0">
                    <SettingSelect
                        value={value}
                        options={options}
                        onValueChange={handleChange}
                        disabled={saving}
                        aria-label={localize("defaultModel.title")}
                    />
                </div>
            </div>
            {implicitLast && resolved && (
                <p className="text-right text-caption text-text-3">
                    {localize(reason)}
                </p>
            )}
            {!resolved ? (
                <p role="status" className="text-right text-caption text-warning">
                    {localize("defaultModel.noAvailableModels")}
                </p>
            ) : missingPin && (
                <p role="status" className="text-right text-caption text-warning">
                    {localize(unavailable.key, unavailable.options)}
                </p>
            )}
        </div>
    );
}
