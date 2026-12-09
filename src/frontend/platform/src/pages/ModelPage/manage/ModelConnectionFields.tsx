import { Input, Select } from "@bisheng/ui";
import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import type { RefObject } from "react";
import { useTranslation } from "react-i18next";
import { CustomForm, type CustomFormHandle } from "./CustomForm";
import { ModelFieldHint as QuestionTooltip } from "./ModelFieldHint";
import {
  matchesProviderSearch,
  providerSelectOptions,
  type ModelProviderEntry,
} from "./modelProviders";
import type { ProviderConfig } from "./speechConfig";

export interface ModelConnectionFieldsProps {
  isCreate: boolean;
  providers: ModelProviderEntry[];
  type: string;
  name: string;
  nameError: string;
  config: ProviderConfig;
  modelTypes: string[];
  apiKeySite?: string;
  formRef: RefObject<CustomFormHandle>;
  onTypeChange: (type: string) => void;
  onNameChange: (name: string) => void;
  onConnectionChange: () => void;
}

/** Interface format, provider name and the provider's connection fields. */
export function ModelConnectionFields({
  isCreate,
  providers,
  type,
  name,
  nameError,
  config,
  modelTypes,
  apiKeySite,
  formRef,
  onTypeChange,
  onNameChange,
  onConnectionChange,
}: ModelConnectionFieldsProps) {
  const { t } = useTranslation(["bs", "model"]);
  const selectLabels = useSelectLabels();
  return (
    <>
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
          disabled={!isCreate}
          value={type || null}
          onChange={(value) => {
            if (value) onTypeChange(String(value));
          }}
          filterOption={(keyword, option) =>
            matchesProviderSearch(
              keyword,
              option,
              t("model.openaiCompatibleSearchWords"),
            )
          }
          options={providerSelectOptions(providers, (group) =>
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
          value={name}
          onChange={(e) => onNameChange(e.target.value)}
        ></Input>
        {nameError && (
          <span className="text-red-500 text-xs">{nameError}</span>
        )}
      </div>
      <CustomForm
        ref={formRef}
        showDefault={isCreate}
        provider={type}
        formData={config}
        modelTypes={modelTypes}
        providerName={providers.find((el) => el.value === type)?.name}
        apiKeySite={apiKeySite}
        onConnectionChange={onConnectionChange}
      />
    </>
  );
}
