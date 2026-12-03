// @ts-strict-ignore
import { LoadingIcon } from "@/components/bs-icons/loading";
import {
  Alert,
  Button,
  Input,
  Select,
  Switch,
  toast,
  Tooltip as ShadTooltip,
} from "@bisheng/ui";
import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { isNumberDraftWithinBounds } from "@/utils/fieldValidation";
import { ModelFieldHint as QuestionTooltip } from "./ModelFieldHint";
import { generateUUID } from "@/components/bs-ui/utils";
import { locationContext } from "@/contexts/locationContext";
import { userContext } from "@/contexts/userContext";
import {
  addLLmServer,
  getLLmServerDetail,
  updateLLmServer,
} from "@/controllers/API/finetune";
import { showApiError } from "@/controllers/request";
import { useAdminScope } from "@/hooks/useAdminScope";
import { ArrowLeft, Plus } from "lucide-react";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import i18next from "i18next";
import { useTranslation } from "react-i18next";
import { CustomForm } from "./CustomForm";
import { ModelDiscovery } from "./ModelDiscovery";
import { discoveredModelConfig } from "./modelDiscoveryState";
import { ModelItem } from "./ModelItem";
import { nextModelName, trimModelNames } from "./modelNameTrim";
import { confirmPriceChanges } from "./ModelPriceConfirm";
import {
  changedPrices,
  findModelError,
  loadedPricing,
  providerNameErrorKey,
  saveFailureMessage,
  withChangedPricing,
} from "./modelSavePayload";
import {
  bishengModelProvider,
  matchesProviderSearch,
  modelProvider,
  providerSelectOptions,
} from "./modelProviders";
import {
  canManageModelSettings,
  canShareToChildren,
  isGlobalSuperUser,
} from "./permissions";
import { ModelConfigActions, ModelRemovalDialog } from "./ModelRemovalDialog";
import { SharedTenantsField } from "./SharedTenantsField";
import { SharingImpactDialog, useSharingConfirm } from "./SharingImpactDialog";
import { useModelRemoval } from "./useModelRemoval";
import { useLinsightConfig } from "./tabs/WorkbenchModel";
import { useModelProviderInfo } from "./useLink";

export const defaultForm = {
  id: null as any,
  type: "",
  name: "",
  limit_flag: false,
  limit: 1,
  config: {},
  models: [],
  // Root-only: the child tenants this provider is shared with. A new
  // provider is shared with none until the admin picks children.
  shared_child_ids: [] as number[],
  sharing_pending_plan: null,
  // Echoed by the backend so we can hide the toggle on Root servers
  // viewed under a Child scope (those rows are read-only anyway).
  is_root_shared_readonly: false,
  tenant_id: undefined,
};

interface ModelConfigProps {
  id: number;
  onGetName: (name: string) => string;
  onBack: () => void;
  onReload?: () => void;
  onBerforSave: (id: number | null, name: string) => boolean;
  onAfterSave: (message: string) => void;
}
export default function ModelConfig({
  id,
  onGetName,
  onBack,
  onBerforSave,
  onAfterSave,
}: ModelConfigProps) {
  const { t } = useTranslation(["bs", "model"]);
  const selectLabels = useSelectLabels();
  const { refetch: refetchConfig } = useLinsightConfig();
  const { user } = useContext(userContext);
  const { appConfig } = useContext(locationContext);

  const [formData, setFormData] = useState({ ...defaultForm });
  const [nameError, setNameError] = useState("");
  const [detailError, setDetailError] = useState<unknown>(null);
  const [detailLoading, setDetailLoading] = useState(id !== -1);
  const [detailReload, setDetailReload] = useState(0);
  const [connectionVersion, setConnectionVersion] = useState(0);
  const writable =
    canManageModelSettings(user) &&
    !formData.is_root_shared_readonly;
  const removal = useModelRemoval({
    enabled: writable && !detailLoading && !detailError,
    identityKey: [
      id,
      user?.user_id,
      user?.tenant_id,
      user?.role,
      user?.is_global_super,
      user?.is_child_admin,
    ].join(":"),
  });
  const { rememberBaseline } = removal;
  const sharing = useSharingConfirm();
  const sharingBaseline = useRef<number[]>([]);

  // Create mode reads the admin scope fresh instead of taking it from the
  // list page: the scope is a server-side lease that can expire while the
  // user sits on the list, and only the value at open time matches the
  // tenant the backend will write on save.
  const isCreate = id === -1;
  const { scope: adminScope } = useAdminScope({
    enabled:
      appConfig.multiTenantEnabled && isGlobalSuperUser(user) && isCreate,
  });
  const showShareToggle = canShareToChildren({
    multiTenantEnabled: appConfig.multiTenantEnabled,
    user,
    isCreate,
    serverTenantId: formData.tenant_id,
    scopeTenantId: adminScope.scope_tenant_id,
  });

  // Prices as loaded; unchanged ones are left out of the save (see withChangedPricing).
  const pricingBaseline = useRef(loadedPricing([]));
  useEffect(() => {
    let active = true;
    setDetailError(null);
    setFormData({ ...defaultForm });
    rememberBaseline([]);
    sharingBaseline.current = [];
    setDetailLoading(id !== -1);
    pricingBaseline.current = loadedPricing([]);
    if (id === -1) return;
    void getLLmServerDetail(id)
      .then((res) => {
        if (!active) return;
        rememberBaseline(res.models);
        pricingBaseline.current = loadedPricing(res.models);
        sharingBaseline.current = res.shared_child_ids ?? [];
        setFormData({ ...res, shared_child_ids: res.shared_child_ids ?? [] });
      })
      .catch((error) => {
        if (!active) return;
        setDetailError(error);
        showApiError(error);
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [id, detailReload, rememberBaseline]);

  const handleTypeChange = (val) => {
    const name = onGetName(
      _modelProvider.find((el) => el.value === val).name || "",
    );
    const models = [];
    setFormData({ ...formData, type: val, name, config: {}, models });
  };

  const handleAddModel = () => {
    const model = {
      id: generateUUID(32),
      name: nextModelName(formData.models),
      model_name: "",
      model_type: "llm",
      voice: "",
    };
    const newModels = [...formData.models, model];
    setFormData({ ...formData, models: newModels });
  };

  const handleDelete = (index) => {
    const models = formData.models.filter((el, i) => index !== i);
    setFormData({ ...formData, models });
  };

  const handleModelChange = (name, type, index) => {
    const models = formData.models.map((el, i) =>
      index === i
        ? {
            ...el,
            config: type === el.model_type ? el.config : {},
            model_name: name,
            model_type: type,
            voice: type === "tts" ? el.voice || "" : "",
          }
        : el,
    );
    setFormData({ ...formData, models });

    return formData.models.find(
      (el, i) => index !== i && el.model_name === name,
    );
  };

  const handleModelConfig = (config, index) => {
    const models = formData.models.map((el, i) =>
      index === i
        ? {
            ...el,
            config,
          }
        : el,
    );
    setFormData({ ...formData, models });
  };

  const formRef = useRef(null);
  const [isLoading, setIsLoading] = useState(false);
  const handleSave = async () => {
    if (!writable || isLoading || removal.active) return;
    if (
      formData.limit_flag &&
      (!Number.isFinite(Number(formData.limit)) || Number(formData.limit) < 1)
    )
      return;
    setIsLoading(true);
    try {
      const providerError = onBerforSave(formData.id, formData.name)
        ? "model.duplicateServiceProviderName"
        : providerNameErrorKey(formData.name) && "model.duplicateServiceProviderNameValidation";
      if (providerError) return toast.show({ type: "warning", message: t(providerError) });
      const [config, errorKey] = formRef.current.getData();
      if (errorKey) {
        return toast.show({
          type: "warning",
          message: `${errorKey} ${t("model.notBeEmpty")}`,
        });
      }

      const normalizedModels = trimModelNames(formData.models);
      setFormData({ ...formData, models: normalizedModels });
      const modelError = findModelError(normalizedModels);
      if (modelError) return toast.show({ type: "warning", message: t(modelError) });

      setIsLoading(false); // waiting for the price confirmation is not a save in progress
      if (!(await confirmPriceChanges(changedPrices(normalizedModels, pricingBaseline.current)))) return;
      if (
        showShareToggle &&
        !isCreate &&
        !(await sharing.confirm(id, formData.name, sharingBaseline.current, formData.shared_child_ids))
      )
        return;
      setIsLoading(true);
      const saveData = {
        ...formData,
        models: withChangedPricing(normalizedModels, pricingBaseline.current),
        config,
      };

      if (id === -1) {
        await addLLmServer(saveData).then((res) => {
          onAfterSave(res.code === 10803 ? res.msg : t("model.addSuccess"));
          onBack();
        });
      } else {
        if (!(await removal.saveUpdate(saveData, updateLLmServer))) return;
        onAfterSave(t("model.saveSuccess"));
        onBack();
      }
      refetchConfig();
    } catch (error) {
      const generic = String(i18next.t("api_errors:fallback"));
      toast.show({
        type: "error",
        message: saveFailureMessage(error, generic) ?? t("model.saveFailed", { ns: "model" }),
      });
    } finally {
      setIsLoading(false);
    }
  };

  const handleModelDel = async () => {
    if (!writable || isLoading || removal.active) return;
    if (!(await removal.requestDelete(id))) return;
    onAfterSave(t("model.deleteSuccess"));
    refetchConfig();
    onBack();
  };

  const _modelProvider = useMemo(() => {
    return (
      id === -1 ? modelProvider : [...modelProvider, bishengModelProvider]
    ).map((provider) => ({
      ...provider,
      name: provider.labelKey ? t(provider.labelKey) : provider.name,
    }));
  }, [id, t]);

  const providerInfo = useModelProviderInfo(formData.type);

  if (!formData)
    return (
      <div className="absolute left-0 top-0 z-10 flex h-full w-full items-center justify-center bg-[rgba(255,255,255,0.6)] dark:bg-blur-shared">
        <LoadingIcon />
      </div>
    );

  if (detailLoading)
    return (
      <div role="status">
        <LoadingIcon />
      </div>
    );
  if (detailError)
    return (
      <Alert
        type="error"
        live
        description={
          detailError instanceof Error
            ? detailError.message
            : String(t("api_errors:fallback"))
        }
        actions={[
          {
            label: t("retry", { ns: "knowledge" }),
            onClick: () => setDetailReload((value) => value + 1),
          },
        ]}
      />
    );

  return (
    <div className="relative size-full py-4">
      <div className="flex ml-6 items-center gap-x-3">
        <ShadTooltip content={t("back", { ns: "bs" })} side="right">
          <button
            className="extra-side-bar-buttons w-[36px]"
            disabled={isLoading || removal.active}
            onClick={() => onBack()}
          >
            <ArrowLeft strokeWidth={1.5} className="side-bar-button-size" />
          </button>
        </ShadTooltip>
        <span>
          {id === -1 ? t("model.addModel") : t("model.modelConfiguration")}
        </span>
      </div>
      <fieldset
        disabled={!writable || isLoading || removal.active}
        className="w-full max-w-4xl min-w-64 px-4 pb-10 mx-auto mt-6 h-[calc(100vh-220px-var(--license-banner-h,0px))] overflow-y-auto"
      >
        <h3 className="mb-3 text-sm font-medium">
          {t("model.connectionSettings", { ns: "model" })}
        </h3>
        <div className="mb-2">
          <Label className="bisheng-label">
            {" "}
            {t("model.interModelFormat")}
          </Label>
          <Select
            {...selectLabels}
            aria-label={t("model.providerType")}
            disabled={id !== -1}
            value={formData.type || null}
            onChange={(value) => {
              if (value) handleTypeChange(value);
            }}
            filterOption={(keyword, option) =>
              matchesProviderSearch(
                keyword,
                option,
                t("model.openaiCompatibleSearchWords"),
              )
            }
            options={providerSelectOptions(_modelProvider, (group) =>
              t(`model.providerGroups.${group}`),
            )}
          />
        </div>
        <div className="mb-2">
          <Label className="bisheng-label inline-flex items-center">
            <span>{t("model.serviceProviderName")}</span>
            <QuestionTooltip
              className="ml-1"
              content={t("model.serviceProviderNameTooltip")}
            />
          </Label>
          <Input
            value={formData.name}
            onChange={(e) => {
              const name = e.target.value;
              setFormData({ ...formData, name });
              const nameErrorKey = providerNameErrorKey(name);
              setNameError(nameErrorKey ? t(nameErrorKey) : "");
            }}
          ></Input>
          {nameError && (
            <span className="text-red-500 text-xs">{nameError}</span>
          )}
        </div>
        <CustomForm
          ref={formRef}
          showDefault={id === -1}
          provider={formData.type}
          formData={formData.config}
          modelTypes={formData.models.map((model) => model.model_type)}
          providerName={
            _modelProvider.find((el) => el.value === formData.type)?.name
          }
          apiKeySite={providerInfo?.apiKeyUrl}
          onConnectionChange={() =>
            setConnectionVersion((version) => version + 1)
          }
        />
        <div className={formData.type ? "visible" : "invisible"}>
          <section className="mt-6 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-sm font-medium">
                  {t("model.configuredModels", {
                    ns: "model",
                    count: formData.models.length,
                  })}
                </h3>
                <p className="mt-1 text-xs text-muted-foreground">
                  {t("model.configuredModelsHint", { ns: "model" })}
                </p>
              </div>
              <div className="flex gap-2">
                <ModelDiscovery
                  provider={formData.type}
                  connectionVersion={connectionVersion}
                  existing={formData.models.map((model) =>
                    model.model_name.trim(),
                  )}
                  getConnection={(quiet) => {
                    const [config] = formRef.current.getData();
                    const missing = formRef.current.getCatalogError();
                    if (missing) {
                      if (!quiet)
                        toast.show({
                          type: "warning",
                          message: `${missing} ${t("model.notBeEmpty")}`,
                        });
                      return null;
                    }
                    return {
                      provider: formData.type,
                      config,
                      ...(id !== -1 ? { server_id: id } : {}),
                    };
                  }}
                  onImport={(catalog) =>
                    setFormData((previous) => {
                      const names = new Set(
                        previous.models.map((model) => model.model_name.trim()),
                      );
                      const models = catalog
                        .filter((model) => !names.has(model.model_name))
                        .map((model) => ({
                          id: generateUUID(32),
                          name: model.display_name,
                          model_name: model.model_name,
                          model_type: model.model_type,
                          config: discoveredModelConfig(previous.type, model),
                          voice: "",
                        }));
                      return {
                        ...previous,
                        models: [...previous.models, ...models],
                      };
                    })
                  }
                />
                <Button
                  size="small"
                  variant="text"
                  color="default"
                  onClick={handleAddModel}
                >
                  <Plus className="mr-1 size-4" />
                  {t("model.addModelManually", { ns: "model" })}
                </Button>
              </div>
            </div>
            {formData.models.length > 0 ? (
              <div className="rounded-md border divide-y">
                {formData.models.map((m, i) => (
                  <ModelItem
                    key={m.id}
                    data={m}
                    type={formData.type}
                    onInput={(name, type) => handleModelChange(name, type, i)}
                    onConfig={(config) => handleModelConfig(config, i)}
                    onDelete={() => handleDelete(i)}
                  />
                ))}
              </div>
            ) : (
              <div className="rounded-md border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">
                {t("model.noConfiguredModels", { ns: "model" })}
              </div>
            )}
            {providerInfo && (
              <a
                href={providerInfo.modelUrl}
                target="_blank"
                rel="noreferrer"
                className="inline-block text-xs text-primary"
              >
                {t("model.visitOfficialWebsiteToViewAvailableModels")}
              </a>
            )}
          </section>
          <section className="mt-6 border-t pt-4">
            <h3 className="mb-3 text-sm font-medium">
              {t("model.serviceSettings", { ns: "model" })}
            </h3>
            <div className="mb-2">
              <div className="flex items-center gap-x-6">
                <Label className="bisheng-label">
                  {t("model.dailyCallLimit")}
                </Label>
                <Switch
                  checked={formData.limit_flag}
                  onCheckedChange={(val) =>
                    setFormData((form) => ({ ...form, limit_flag: val }))
                  }
                />
                <div
                  className={`flex items-center gap-x-2 ${formData.limit_flag ? "" : "invisible"}`}
                >
                  <Input
                    type="number"
                    value={formData.limit}
                    onChange={(e) => {
                      if (
                        !isNumberDraftWithinBounds(e.currentTarget.value, {
                          min: 1,
                        })
                      )
                        return;
                      setFormData({
                        ...formData,
                        limit: Number(e.target.value),
                      });
                    }}
                    className="w-24 h-8"
                  ></Input>
                  <span>{t("model.timesPerDay")}</span>
                </div>
              </div>
            </div>
            {showShareToggle && (
              <SharedTenantsField
                value={formData.shared_child_ids}
                onChange={(ids) => setFormData((form) => ({ ...form, shared_child_ids: ids }))}
                pendingPlan={formData.sharing_pending_plan}
                disabled={!writable}
              />
            )}
          </section>
        </div>
      </fieldset>
      <ModelConfigActions
        showDelete={!isCreate}
        writable={writable}
        canSave={!!formData.type}
        saving={isLoading}
        active={removal.active}
        onDelete={handleModelDel}
        onCancel={onBack}
        onSave={handleSave}
      />
      <ModelRemovalDialog
        view={removal.view}
        onCancel={removal.cancel}
        onConfirm={removal.confirm}
        onRefresh={removal.refresh}
        onLoadMore={removal.loadMore}
      />
      <SharingImpactDialog view={sharing.view} onCancel={sharing.cancel} onConfirm={sharing.accept} />
    </div>
  );
}
