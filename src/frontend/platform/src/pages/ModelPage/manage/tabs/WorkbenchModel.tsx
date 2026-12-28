import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import modelDefaults from "../../../../../public/locales/zh-Hans/model.json";
import { useDshBrowserConfig } from "@/hooks/useDshBrowserConfig";
// @ts-strict-ignore
import { shouldRetryApiError } from "@bisheng/api-client";
import { Button, Cascader, toast } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";


import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import {
  MODEL_CASCADER_PANEL_CLASS,
  fromModelCascaderValue,
  toModelCascaderOptions,
  toModelCascaderValue,
} from "@/components/bs-comp/formFields/modelOptions";

import { ModelFieldHint } from "../ModelFieldHint";
import { getLinsightModelEnvelope, updateLinsightModelConfig } from "@/controllers/API/finetune";
import { showApiError } from "@/controllers/request";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { managementRequestScope } from '@/controllers/managementScope';
import { getModelVisibility } from "@/controllers/API/dshUnified";
import { useModel } from "..";
import { UserSelectableModels } from "../UserSelectableModels";
import { updateModelMetadata } from "../userModelMetadata";
import { PromptDialog } from "./PromptDialog";
import { SharedToolSettings } from "./SharedToolSettings";

const MEMORY_PROMPT_MAX_LENGTH = 10000;
type LinsightEnvelope = Awaited<ReturnType<typeof getLinsightModelEnvelope>>;

export const ModelSelect = ({
  required = false,
  close = false,
  label,
  tooltipText = "",
  value,
  options,
  onChange,
  placeholder = "",
  disabled = false,
  testId = undefined,
  action = null,
}) => {
  const { t } = useTranslation();
  const selectLabels = useSelectLabels();
  const cascaderOptions = useMemo(() => toModelCascaderOptions(options, value, t('references.unavailable')), [options, value, t]);
  const cascaderValue = useMemo(() => toModelCascaderValue(value, options, true), [options, value]);

  return (
    <div className="min-w-0" data-testid={testId}>
      <div className="flex items-center justify-between gap-4">
        <Label className="bisheng-label inline-flex items-center">
          <span>{label}</span>
          {required && <span className="text-red-500 text-xs">*</span>}
          {tooltipText && <ModelFieldHint className="ml-1" content={tooltipText}></ModelFieldHint>}
        </Label>
        {action}
      </div>
      <Cascader
        {...selectLabels}
        className="w-full"
        panelClassName={MODEL_CASCADER_PANEL_CLASS}
        options={cascaderOptions}
        value={cascaderValue}
        allowClear={close}
        disabled={disabled}
        onChange={(path) => onChange(fromModelCascaderValue(path))}
        placeholder={placeholder || t("build.selectModel")}
        aria-label={typeof label === "string" && label ? label : t("build.selectModel")}
        backLabel={t("sharedUi.back")}
        doneLabel={t("sharedUi.done")}
        searchPlaceholder={t("sharedUi.searchModels")}
      />
    </div>
  );
};

/** Tenant default for new conversations; saved with the rest of this page. */
function ChatDefaultModelField({ value, options, onChange, disabled }) {
  const { t } = useTranslation("model");
  const modelId = value ? Number(value) : null;
  const visibility = useQuery({
    queryKey: ["model-visibility", managementRequestScope(), modelId],
    queryFn: ({ signal }) => getModelVisibility(modelId, signal),
    enabled: !!modelId,
    retry: false,
  });
  return (
    <div className="max-w-[880px] space-y-1">
      <ModelSelect close label={t("model.defaultModel")} value={value} options={options} onChange={onChange} disabled={disabled} />
      <p className="text-xs text-muted-foreground">{t("model.defaultModelHelp")}</p>
      {/* Only a reminder: employees who cannot see it keep their last pick. */}
      {modelId && visibility.data && !visibility.data.everyone && (
        <p role="status" className="text-xs text-warning">{t("model.defaultModelPartiallyVisible")}</p>
      )}
    </div>
  );
}

export default function WorkbenchModel({ data, onBack }) {
  const { config: enterpriseConfig } = useDshBrowserConfig();
  const { llmOptions, asrModel, ttsModel } = useModel();
  const { t } = useTranslation("model");

  const [form, setForm] = useState<any>({
    linsightDefaultModelId: null,
    chatDefaultModelId: null,
    asrModelId: null,
    ttsModelId: null,
    knowledgeSpaceLlmId: null,
    chatTitleLlmId: null,
    memoryLlmId: null,
    imageReadModelId: null,
    assistantOptimizationModelId: null,
    models: [],
  });

  const [saveload, setSaveLoad] = useState(false);

  const { data: linsightConfig, isLoading: loading, refetch: refetchConfig, error } = useLinsightConfig();
  const queryClient = useQueryClient();
  const hydratedConfig = useRef<string | null>(null);

  const unavailableConfiguredModels = useMemo(() => {
    const available = new Set(data.flatMap((server) => server.models
      .filter((model) => model.online && model.model_type === "llm")
      .map((model) => String(model.id))));
    return form.models.filter((model) => !available.has(String(model.id)));
  }, [data, form.models]);

  // Look up the model's own name from the cascader options by id, used as
  // the default displayName when the admin leaves it empty.
  const findModelLabel = (id) => {
    if (!id) return "";
    for (const group of llmOptions) {
      const hit = group.children?.find((el) => el.value == id);
      if (hit) return hit.label;
    }
    return "";
  };

  const handleDefaultModelChange = (field: "linsightDefaultModelId" | "chatDefaultModelId", value: string | null) => {
    setForm((prev) => ({
      ...prev,
      [field]: value,
      // The backend requires defaults to belong to the selectable-model catalog.
      models: value ? updateModelMetadata(prev.models, { id: Number(value), model_name: findModelLabel(value) }, {}) : prev.models,
    }));
  };

  const submitConfig = async () => {
    const {
      linsightDefaultModelId,
      chatDefaultModelId,
      asrModelId,
      ttsModelId,
      chatTitleLlmId,
      memoryLlmId,
      imageReadModelId,
      assistantOptimizationModelId,
      models,
    } = form;
    setSaveLoad(true);
    try {
      const data = {
        abstract_prompt: linsightConfig?.abstract_prompt,
        knowledge_space_llm: linsightConfig?.knowledge_space_llm,
        // Empty displayName falls back to the model's own name so the
        // workspace model picker never renders a blank option.
        models: models.map((m) => ({ ...m, displayName: m.displayName?.trim() || findModelLabel(m.id) })),
        // Linsight default executor model: one of the workbench chat models' id.
        linsight_default_model_id: linsightDefaultModelId ? String(linsightDefaultModelId) : null,
        // Daily-mode default model: independent sibling of the Linsight default.
        chat_default_model_id: chatDefaultModelId ? String(chatDefaultModelId) : null,
        asr_model: asrModelId ? { id: String(asrModelId) } : null, // Accept an empty value.
        tts_model: ttsModelId ? { id: String(ttsModelId) } : null, // Accept an empty value.
        // Model that names new conversations (workbench, knowledge spaces, apps).
        chat_title_llm: chatTitleLlmId ? { id: String(chatTitleLlmId) } : null, // Accept an empty value.
        // Model that consolidates long-term memory; empty falls back to the first daily-chat model.
        memory_llm: memoryLlmId ? { id: String(memoryLlmId) } : null,
        // Edited in its own dialog; sent unchanged so this save does not clear it.
        memory_prompt: linsightConfig?.memory_prompt ?? null,
        image_read_model: imageReadModelId ? { id: String(imageReadModelId) } : null,
        ...(assistantOptimizationModelId &&
          String(assistantOptimizationModelId) !== String(linsightConfig?.assistant_optimization_model_id)
          ? { assistant_optimization_model_id: Number(assistantOptimizationModelId) }
          : {}),
      };

      await updateLinsightModelConfig(data);
      toast.show({ type: "success", message: String(t("model.saveSuccess") ?? "") });
      let updatedConfig;
      try {
        updatedConfig = await refetchConfig({ throwOnError: true });
      } catch (refreshError) {
        // The write committed. Keep the accepted form and report only the failed refresh.
        showApiError(refreshError);
        return;
      }

      // Apply refreshed data only when the refresh succeeds.
      const newConfig = updatedConfig.data;
      setForm({
        linsightDefaultModelId: newConfig?.linsight_default_model_id || null,
        chatDefaultModelId: newConfig?.chat_default_model_id || null,
        asrModelId: newConfig?.asr_model?.id || null,
        ttsModelId: newConfig?.tts_model?.id || null,
        chatTitleLlmId: newConfig?.chat_title_llm?.id || null,
        memoryLlmId: newConfig?.memory_llm?.id || null,
        imageReadModelId: newConfig?.image_read_model?.id || null,
        assistantOptimizationModelId: newConfig?.assistant_optimization_model_id ?? null,
        knowledgeSpaceLlmId: newConfig?.knowledge_space_llm?.id || null,
        models: newConfig?.models || [],
      });
    } catch (err) {
      showApiError(err);
      throw err;
    } finally {
      setSaveLoad(false);
    }
  };

  // Saves the prompt alone, on top of the stored settings: unsaved edits on this page are neither sent nor lost.
  const handleSaveMemoryPrompt = async (prompt: string) => {
    const saved = { ...linsightConfig, memory_prompt: prompt };
    delete saved.assistant_optimization_model_id;
    delete saved.default_memory_prompt;
    await updateLinsightModelConfig(saved);
    queryClient.setQueryData<LinsightEnvelope>(linsightConfigKey(), (env) =>
      env && { ...env, data: { ...env.data, memory_prompt: prompt } });
    toast.show({ type: "success", message: String(t("model.promptSaved") ?? "") });
  };

  const handleSave = () => {
    if (form.models.some((model) => String(model.description ?? "").length > 50)) return;
    const errors = [];
    // Every online chat model is offered by default (narrowed by visibility), so
    // the stored list only holds optional labels and may be empty.
    // Reject blank rows: a model without an id serializes to `{ id: '' }`,
    // which reaches the client model picker as <SelectItem value="">
    // (empty string) and crashes the whole page in Radix. Force the admin
    // to pick a model or remove the empty row before saving.
    if (form.models.some((model) => !model.id)) {
      errors.push(t("model.chatModelRowRequired"));
    }
    if (errors.length) {
      toast.show({ type: "error", message: errors.filter(Boolean).join("\n") });
      return;
    }

    void submitConfig().catch(showApiError);
  };

  useEffect(() => {
    if (error) {
      return;
    }

    // Update the form and cache once the configuration is ready.
    if (linsightConfig) {
      // The prompt is not part of this form: when only it changed, keep the unsaved edits.
      const fields = JSON.stringify({ ...linsightConfig, memory_prompt: undefined });
      if (hydratedConfig.current === fields) return;
      hydratedConfig.current = fields;
      setForm({
        linsightDefaultModelId: linsightConfig.linsight_default_model_id || null,
        chatDefaultModelId: linsightConfig.chat_default_model_id || null,
        asrModelId: linsightConfig.asr_model?.id || null,
        ttsModelId: linsightConfig.tts_model?.id || null,
        chatTitleLlmId: linsightConfig.chat_title_llm?.id || null,
        memoryLlmId: linsightConfig.memory_llm?.id || null,
        imageReadModelId: linsightConfig.image_read_model?.id || null,
        assistantOptimizationModelId: linsightConfig.assistant_optimization_model_id ?? null,
        knowledgeSpaceLlmId: linsightConfig.knowledge_space_llm?.id || null,
        models: linsightConfig.models || [],
      });
    }
  }, [linsightConfig, error, defalutPrompt, t]);

  if (loading)
    return (
      <div className="absolute w-full h-full top-0 left-0 flex justify-center items-center z-10 bg-[rgba(255,255,255,0.6)] dark:bg-blur-shared">
        <LoadingState size="page" />
      </div>
    );
  return (
    <div className="w-full max-w-[1440px] mx-auto gap-y-4 flex flex-col mt-8 relative">
      <UserSelectableModels
        data={data}
        configuredModels={form.models}
        enterpriseEnabled={!!(enterpriseConfig?.credit_billing_enabled ?? enterpriseConfig?.enabled)}
        disabled={saveload || !linsightConfig}
        defaultModel={
          <ChatDefaultModelField
            value={form.chatDefaultModelId}
            options={llmOptions}
            // A pick made while saving would be overwritten by the refresh after the save.
            disabled={saveload || !linsightConfig}
            onChange={(val) => handleDefaultModelChange("chatDefaultModelId", val)}
          />
        }
        onMetadataChange={(model, changes) =>
          setForm((prev) => ({
            ...prev,
            models: updateModelMetadata(prev.models, model, changes),
          }))
        }
      />
      {unavailableConfiguredModels.length > 0 && <section className="space-y-2 rounded-md border p-4" data-testid="system-model-unavailable">
        <h3 className="text-sm font-medium">{t("model.unavailableConfiguredModels")}</h3>
        <ul className="space-y-2">
          {unavailableConfiguredModels.map((model) => {
            const label = model.displayName || model.name || String(model.id);
            return <li key={model.id} className="flex items-center justify-between gap-4">
              <span className="min-w-0 break-words text-sm">{label} · {model.id}</span>
              <Button variant="text" size="small" color="default" disabled={saveload || !linsightConfig}
                aria-label={`${t("model.removeConfiguredModel")}: ${label}`}
                onClick={() => setForm((prev) => ({ ...prev, models: prev.models.filter((row) => String(row.id) !== String(model.id)) }))}>
                {t("model.removeConfiguredModel")}
              </Button>
            </li>;
          })}
        </ul>
      </section>}
      <details className="mt-2 border-t pt-4">
        <summary className="cursor-pointer text-sm text-muted-foreground" data-testid="system-model-other-settings">
          {t("model.otherModelSettings")}
        </summary>
        <div className="mt-4 max-w-[880px] space-y-4">
          <ModelSelect
            close
            label={t("model.linsightDefaultModel")}
            tooltipText={`${t("model.linsightDefaultModelTooltip")} ${t("model.defaultModelVisibilityNote")}`}
            value={form.linsightDefaultModelId}
            options={llmOptions}
            onChange={(val) => handleDefaultModelChange("linsightDefaultModelId", val)}
          />
          <h3 className="bisheng-label">{t("model.workbenchVoiceModel")}</h3>
          <div className="border rounded-lg p-4 -mt-3 space-y-4">
            <ModelSelect
              close
              label={t("model.asrModel")}
              tooltipText={t("model.asrModelTooltip")}
              value={form.asrModelId}
              options={asrModel}
              onChange={(val) => setForm({ ...form, asrModelId: val })}
            />
            <ModelSelect
              close
              label={t("model.ttsModel")}
              tooltipText={t("model.ttsModelTooltip")}
              value={form.ttsModelId}
              options={ttsModel}
              onChange={(val) => setForm({ ...form, ttsModelId: val })}
            />
          </div>
          <ModelSelect
            close
            label={t("model.sessionTitleGenerationModel")}
            tooltipText={t("model.sessionTitleGenerationModelTooltip")}
            value={form.chatTitleLlmId}
            options={llmOptions}
            onChange={(val) => setForm({ ...form, chatTitleLlmId: val })}
          />
          <ModelSelect
            close
            label={t("model.memoryLlm")}
            tooltipText={t("model.memoryLlmTooltip")}
            value={form.memoryLlmId}
            options={llmOptions}
            onChange={(val) => setForm({ ...form, memoryLlmId: val })}
            action={
              <PromptDialog
                value={linsightConfig?.memory_prompt?.trim() ? linsightConfig.memory_prompt : linsightConfig?.default_memory_prompt ?? ""}
                defaultValue={linsightConfig?.default_memory_prompt}
                label={t("model.memoryPrompt")}
                description={t("model.memoryPromptHint")}
                maxLength={MEMORY_PROMPT_MAX_LENGTH}
                onSave={handleSaveMemoryPrompt}
                asChild
              >
                <Button variant="link" size="small" className="h-auto px-0" disabled={saveload || !linsightConfig}>
                  <Outlined.Setting size={14} className="mr-1" />
                  {t("model.editPromptButton")}
                </Button>
              </PromptDialog>
            }
          />
          <ModelSelect
            close
            label={t("model.imageReadingModel")}
            value={form.imageReadModelId}
            options={llmOptions}
            onChange={(val) => setForm({ ...form, imageReadModelId: val })}
          />
          <SharedToolSettings disabled={saveload || !linsightConfig} />
          <ModelSelect
            label={t("model.assistantAutoOptimizationModel")}
            testId="system-model-assistant-optimization"
            value={form.assistantOptimizationModelId}
            options={llmOptions}
            onChange={(value) => setForm({ ...form, assistantOptimizationModelId: value })}
          />
        </div>
      </details>
      <div className="mt-6 flex justify-end gap-4">
        <Button variant="outlined" color="default" onClick={onBack}>
          {t("model.cancel")}
        </Button>
        <Button disabled={saveload || !linsightConfig} onClick={handleSave} loading={saveload} data-testid="system-model-save-workbench">
          {t("model.save")}
        </Button>
      </div>
    </div>
  );
}

const linsightConfigKey = () => ["linsightModelEnvelope", managementRequestScope()];

export function useLinsightConfig() {
  return useQuery({
    queryKey: linsightConfigKey(),
    queryFn: () => getLinsightModelEnvelope({ showError: false }),
    onError: showApiError,
    select: (env) => {
      const cfg = env?.data || {
        models: [],
        abstract_prompt: defalutPrompt,
        linsight_default_model_id: null,
        chat_default_model_id: null,
        asr_model: null,
        tts_model: null,
        knowledge_space_llm: null,
        chat_title_llm: null,
        memory_llm: null,
        image_read_model: null,
      };
      return cfg;
    },
    retry: (failureCount, error) => shouldRetryApiError(error) && failureCount < 1,
  });
}

// Keep the persisted default prompt in its original language, independent of the admin UI locale.
export const defalutPrompt = modelDefaults.model.defaultSummaryPrompt;
