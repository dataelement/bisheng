import { Button, toast } from "@bisheng/ui";
import type {
  DiscoveredModel,
  DiscoveryConnection,
  ModelType,
} from "@/controllers/API/modelDiscovery";
import { Plus } from "lucide-react";
import type { RefObject } from "react";
import { useTranslation } from "react-i18next";
import type { CustomFormHandle } from "./CustomForm";
import type { ModelItemConfig } from "./modelAdvancedParams";
import { ModelDiscovery } from "./ModelDiscovery";
import { ModelItem } from "./ModelItem";

export interface ConfiguredModel {
  id: string | number;
  name: string;
  model_name: string;
  model_type: ModelType;
  config?: ModelItemConfig;
}

export interface ModelListSectionProps {
  provider: string;
  /** Saved server id; null while creating. Lets discovery reuse the stored key. */
  serverId: number | null;
  models: ConfiguredModel[];
  connectionVersion: number;
  formRef: RefObject<CustomFormHandle>;
  modelUrl?: string;
  onImport: (catalog: DiscoveredModel[]) => void;
  onAddModel: () => void;
  onModelInput: (name: string, type: ModelType, index: number) => unknown;
  onModelConfig: (config: ModelItemConfig, index: number) => void;
  onModelDelete: (index: number) => void;
}

/** Configured models: fetch them from the provider, add by hand, edit, delete. */
export function ModelListSection({
  provider,
  serverId,
  models,
  connectionVersion,
  formRef,
  modelUrl,
  onImport,
  onAddModel,
  onModelInput,
  onModelConfig,
  onModelDelete,
}: ModelListSectionProps) {
  const { t } = useTranslation(["bs", "model"]);

  const getConnection = (quiet?: boolean): DiscoveryConnection | null => {
    const form = formRef.current;
    if (!form) return null;
    const [config] = form.getData();
    const missing = form.getCatalogError();
    if (missing) {
      if (!quiet)
        toast.show({
          type: "warning",
          message: `${missing} ${t("model.notBeEmpty")}`,
        });
      return null;
    }
    return {
      provider,
      config,
      ...(serverId !== null ? { server_id: serverId } : {}),
    };
  };

  return (
    <section className="mt-6 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium">
            {t("model.configuredModels", {
              ns: "model",
              count: models.length,
            })}
          </h3>
          <p className="mt-1 text-xs text-muted-foreground">
            {t("model.configuredModelsHint", { ns: "model" })}
          </p>
        </div>
        <div className="flex gap-2">
          <ModelDiscovery
            provider={provider}
            connectionVersion={connectionVersion}
            existing={models.map((model) => model.model_name.trim())}
            getConnection={getConnection}
            onImport={onImport}
          />
          <Button
            size="small"
            variant="text"
            color="default"
            onClick={onAddModel}
          >
            <Plus className="mr-1 size-4" />
            {t("model.addModelManually", { ns: "model" })}
          </Button>
        </div>
      </div>
      {models.length > 0 ? (
        <div className="rounded-md border divide-y">
          {models.map((m, i) => (
            <ModelItem
              key={m.id}
              data={m}
              type={provider}
              onInput={(name, type) => onModelInput(name, type, i)}
              onConfig={(config) => onModelConfig(config, i)}
              onDelete={() => onModelDelete(i)}
            />
          ))}
        </div>
      ) : (
        <div className="rounded-md border border-dashed px-4 py-8 text-center text-sm text-muted-foreground">
          {t("model.noConfiguredModels", { ns: "model" })}
        </div>
      )}
      {modelUrl && (
        <a
          href={modelUrl}
          target="_blank"
          rel="noreferrer"
          className="inline-block text-xs text-primary"
        >
          {t("model.visitOfficialWebsiteToViewAvailableModels")}
        </a>
      )}
    </section>
  );
}
