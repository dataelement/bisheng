// @ts-strict-ignore
import { notification } from "@bisheng/ui";
// src/features/chat-config/ChatConfig.tsx
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";

import { generateUUID } from "@/components/bs-ui/utils";
import { locationContext } from "@/contexts/locationContext";
import {
  getDailyConfigApi,
  getLinsiConfigApi,
  setDailyConfigApi,
  setLinsiConfigApi,
} from "@/controllers/API";
import { showApiError } from "@/controllers/request";
import type { WelcomeExamplesSettings } from "@bisheng/chat/welcome-examples";
import { useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { resolveConfigEnvelope } from "./ConfigInheritanceBanner";
import { isMenuNameTooLong, toStoredMenuName } from "./menuDisplayName";
import { Model } from "./ModelManagement";
import { OrgKbConfig as OrgKbConfigType } from "./OrgKbConfig";

export interface FormErrors {
  homeMenuDisplayName: string;
  welcomeMessage: string;
  functionDescription: string;
  tabDisplayName: string;
  inputPlaceholder: string;
  modelNames: string[] | string[][];
  customSystemPrompt: string;
  model: string;
  kownledgeBase: string;
  applicationCenterWelcomeMessage: string;
  applicationCenterDescription: string;
}

export interface ChatConfigForm {
  menuShow: boolean;

  homeMenuDisplayName: string;

  appCenterMenuDisplayName: string;
  customSystemPrompt: string;
  sidebarIcon: {
    enabled: boolean;
    image: string;
    relative_path: string;
  };
  assistantIcon: {
    enabled: boolean;
    image: string;
    relative_path: string;
  };
  welcomeMessage: string;
  functionDescription: string;
  inputPlaceholder: string;
  applicationCenterWelcomeMessage: string;
  applicationCenterDescription: string;
  models: Model[];
  voiceInput: {
    enabled: boolean;
    model: string;
  };
  knowledgeBase: {
    enabled: boolean;
    prompt: string;
  };
  fileUpload: {
    enabled: boolean;
    prompt: string;
  };

  skillEntry: {
    enabled: boolean;
  };
  recommendedApps: string[];
  welcomeExamples: WelcomeExamplesSettings;

  tabDisplayName?: string;
  orgKbs: OrgKbConfigType[];

  linsightConfig: {
    linsight_entry: boolean;
    input_placeholder: string;
    tools: unknown[];
    tab_display_name: string;
  };
}
export { DailyChatConfig as default } from "./DailyChatConfig";

interface UseChatConfigProps {
  homeMenuDisplayNameRef: React.RefObject<HTMLDivElement>;
  welcomeMessageRef: React.RefObject<HTMLDivElement>;
  functionDescriptionRef: React.RefObject<HTMLDivElement>;
  inputPlaceholderRef: React.RefObject<HTMLDivElement>;
  knowledgeBaseRef: React.RefObject<HTMLDivElement>;
  modelRefs: React.MutableRefObject<(HTMLDivElement | null)[]>;
  customSystemPromptRef: React.RefObject<HTMLDivElement>;
  modelManagementContainerRef: React.RefObject<HTMLDivElement>; // New
}

export const useChatConfig = (
  refs: UseChatConfigProps,
  scopeVersion: number,
  onBeforePersist?: () => Promise<boolean>,
) => {
  const { t } = useTranslation();

  const [formData, setFormData] = useState<ChatConfigForm>({
    // menuShow: true,
    // Fresh-deployment default — overwritten by API value when present.
    customSystemPrompt: t("chatConfig.customSystemPromptDefault"),
    // Blank until configured — the input placeholder shows the default name
    homeMenuDisplayName: "",
    appCenterMenuDisplayName: "",
    sidebarIcon: { enabled: true, image: "", relative_path: "" },
    assistantIcon: { enabled: true, image: "", relative_path: "" },
    welcomeMessage: "",
    functionDescription: "",
    inputPlaceholder: "",
    applicationCenterWelcomeMessage: "",
    applicationCenterDescription: "",
    models: [{ key: generateUUID(4), id: null, name: "", displayName: "", visual: false }],
    voiceInput: { enabled: false, model: "" },
    knowledgeBase: {
      enabled: true,
      prompt: t("chatConfig.internationalization"),
    },
    fileUpload: {
      enabled: true,
      prompt: `{file_content}
{question}`,
    },
    // F035 (v2.6): Add-Skill entry defaults off until admin opts in.
    skillEntry: {
      enabled: false,
    },

    tabDisplayName: t("dailyFullName"),
    orgKbs: [],
    recommendedApps: [],
    welcomeExamples: { enabled: true, items: null },
    linsightConfig: {
      linsight_entry: true,
      input_placeholder: "",
      tools: [],
      tab_display_name: t("chatConfig.taskModeFullName"),
    },
  });

  // Simple deep comparison to avoid circular refresh caused by parent-child mutual setting
  const isDeepEqual = (a: any, b: any) => {
    try {
      return JSON.stringify(a) === JSON.stringify(b);
    } catch {
      return a === b;
    }
  };

  useEffect(() => {
    // Tool usage now lives on each tool group (Build > Tools); the stored
    // `tools` list is kept by the server and no longer edited here.
    setConfigMeta(null);
    Promise.all([getDailyConfigApi(), getLinsiConfigApi()])
      .then(([res, linsightRes]) => {
        const { data: cfg, meta } = resolveConfigEnvelope<any>(res);
        setConfigMeta(meta);
        const linsightCfg = linsightRes ? resolveConfigEnvelope<any>(linsightRes).data || {} : {};
        setFormData((prev) => ({
          ...prev,
          linsightConfig: {
            linsight_entry: linsightCfg.linsight_entry ?? prev.linsightConfig.linsight_entry,
            input_placeholder: linsightCfg.input_placeholder ?? prev.linsightConfig.input_placeholder,
            tools: Array.isArray(linsightCfg.tools) ? linsightCfg.tools : prev.linsightConfig.tools,
            tab_display_name:
              typeof linsightCfg.tab_display_name === "string" && linsightCfg.tab_display_name.trim()
                ? linsightCfg.tab_display_name.trim()
                : prev.linsightConfig.tab_display_name,
          },
        }));
        setFormData((prev) => {
          const mergeObj = (a: any, b: any) => (b != null && typeof b === "object" ? { ...a, ...b } : a);

          // Fresh deployment: no WORKSTATION config row yet. Seed
          // customSystemPrompt from defaults; leave other fields at their
          // initial-state values.
          if (!cfg) {
            return {
              ...prev,
              customSystemPrompt: t("chatConfig.customSystemPromptDefault"),
            };
          }

          // Treat empty string as "not configured" so the default prompt
          // fills in instead of an empty textarea.
          const cfgCustomSystemPrompt =
            typeof cfg.customSystemPrompt === "string" && cfg.customSystemPrompt.trim()
              ? cfg.customSystemPrompt
              : t("chatConfig.customSystemPromptDefault");

          return {
            ...prev,
            // Blank = unconfigured; the placeholder shows the default and the client localizes it
            homeMenuDisplayName:
              typeof cfg.homeMenuDisplayName === "string" ? cfg.homeMenuDisplayName.trim() : "",
            appCenterMenuDisplayName: cfg.appCenterMenuDisplayName ?? prev.appCenterMenuDisplayName,
            welcomeMessage: cfg.welcomeMessage ?? prev.welcomeMessage,
            functionDescription: cfg.functionDescription ?? prev.functionDescription,
            inputPlaceholder: cfg.inputPlaceholder ?? prev.inputPlaceholder,
            applicationCenterWelcomeMessage:
              cfg.applicationCenterWelcomeMessage ?? prev.applicationCenterWelcomeMessage,
            applicationCenterDescription:
              cfg.applicationCenterDescription ?? prev.applicationCenterDescription,
            customSystemPrompt: cfgCustomSystemPrompt,
            sidebarIcon: mergeObj(prev.sidebarIcon, cfg.sidebarIcon),
            assistantIcon: mergeObj(prev.assistantIcon, cfg.assistantIcon),
            knowledgeBase: mergeObj(prev.knowledgeBase, cfg.knowledgeBase),
            fileUpload: mergeObj(prev.fileUpload, cfg.fileUpload),
            // Absent skillEntry (legacy configs) keeps the default-off state.
            skillEntry: mergeObj(prev.skillEntry, cfg.skillEntry),
            tabDisplayName: (() => {
              // Treat empty string / whitespace as "API empty" and don't override defaults.
              const raw = (cfg as any).tabDisplayName ?? (cfg as any).tab_display_name;
              if (typeof raw !== "string") return prev.tabDisplayName;
              const trimmed = raw.trim();
              return trimmed ? trimmed : prev.tabDisplayName;
            })(),
            orgKbs: Array.isArray(cfg.orgKbs) ? cfg.orgKbs : prev.orgKbs,
            recommendedApps: Array.isArray(cfg.recommendedApps) ? cfg.recommendedApps : prev.recommendedApps,
            welcomeExamples: mergeObj(prev.welcomeExamples, cfg.welcomeExamples),
          };
        });
      })
      .catch(showApiError);
  }, [scopeVersion, t]);

  const [errors, setErrors] = useState<FormErrors>({
    homeMenuDisplayName: "",
    welcomeMessage: "",
    functionDescription: "",
    tabDisplayName: "",
    inputPlaceholder: "",
    kownledgeBase: "",
    model: "",
    modelNames: [],
    customSystemPrompt: "",
    applicationCenterWelcomeMessage: "",
    applicationCenterDescription: "",
  });
  const [configMeta, setConfigMeta] = useState<any>(null);

  const handleInputChange = (field: keyof ChatConfigForm, value: string, maxLength: number) => {
    setFormData((prev) => ({ ...prev, [field]: value }));

    if (value.length >= maxLength) {
      setErrors((prev) => ({ ...prev, [field]: t("chatConfig.errors.maxCharacters", { count: maxLength }) }));
    } else {
      setErrors((prev) => ({ ...prev, [field]: "" }));
    }
  };

  // Keep composition and pasted input intact; validate the menu name before saving.
  const handleMenuNameChange = (field: "homeMenuDisplayName", value: string) => {
    setFormData((prev) => ({ ...prev, [field]: value }));
    setErrors((prev) => ({ ...prev, [field]: "" }));
  };

  // F035: edits to the merged task-mode fields (legacy linsight config).
  const handleLinsightChange = (field: "input_placeholder", value: string) => {
    setFormData((prev) => ({
      ...prev,
      linsightConfig: { ...prev.linsightConfig, [field]: value },
    }));
  };

  const toggleFeature = (feature: keyof ChatConfigForm, enabled: boolean) => {
    setFormData((prev) => ({
      ...prev,
      [feature]: { ...prev[feature], enabled },
    }));
  };

  const validateForm = (): {
    isValid: boolean;
    firstErrorRef: React.RefObject<HTMLDivElement> | null;
  } => {
    let isValid = true;
    let firstErrorRef: React.RefObject<HTMLDivElement> | null = null;
    const newErrors: FormErrors = {
      homeMenuDisplayName: "",
      welcomeMessage: "",
      functionDescription: "",
      tabDisplayName: "",
      inputPlaceholder: "",
      kownledgeBase: "",
      model: "",
      modelNames: [],
      applicationCenterWelcomeMessage: "",
      applicationCenterDescription: "",
      customSystemPrompt: "",
    };

    if (isMenuNameTooLong(formData.homeMenuDisplayName)) {
      newErrors.homeMenuDisplayName = t("chatConfig.menuNameTooLong");
      if (!firstErrorRef) firstErrorRef = refs.homeMenuDisplayNameRef;
      isValid = false;
    }

    // Validate welcome message
    if (formData.welcomeMessage.length > 1000) {
      newErrors.welcomeMessage = t("chatConfig.errors.maxCharacters", { count: 1000 });
      if (!firstErrorRef) firstErrorRef = refs.welcomeMessageRef;
      isValid = false;
    }

    // Validate function description
    if (formData.functionDescription.length > 1000) {
      newErrors.functionDescription = t("chatConfig.errors.maxCharacters", { count: 1000 });
      if (!firstErrorRef) firstErrorRef = refs.functionDescriptionRef;
      isValid = false;
    }

    // Validate input placeholder
    if (formData.inputPlaceholder.length > 1000) {
      newErrors.inputPlaceholder = t("chatConfig.errors.maxCharacters", { count: 1000 });
      if (!firstErrorRef) firstErrorRef = refs.inputPlaceholderRef;
      isValid = false;
    }

    if (formData.knowledgeBase.prompt.length > 30000) {
      newErrors.kownledgeBase = t("chatConfig.errors.maxCharacters", { count: 30000 });
      if (!firstErrorRef) firstErrorRef = refs.knowledgeBaseRef;
      isValid = false;
    }

    if (formData.customSystemPrompt?.length > 30000) {
      newErrors.customSystemPrompt = t("chatConfig.errors.maxCharacters", { count: 30000 });
      if (!firstErrorRef) firstErrorRef = refs.customSystemPromptRef;
      isValid = false;
    }

    newErrors.modelNames = [];
    setErrors(newErrors);

    return { isValid, firstErrorRef };
  };

  const { reloadConfig } = useContext(locationContext);

  /**
   * Guard against persisting a form that never received the saved config.
   *
   * This form round-trips whatever the GET handed it, so two states are
   * destructive to save blindly: `is_fallback` (backend served its built-in
   * defaults because nothing resolved) and a null meta (the GET never
   * resolved, leaving the form on its initial defaults). Both look exactly
   * like a deliberate "reset everything" once written back — on 2026-08-13
   * that silently replaced a live workstation config, tools and all.
   */
  const confirmBlindOverwrite = () =>
    new Promise<boolean>((resolve) => {
      bsConfirm({
        title: t("chatConfig.blindOverwriteTitle"),
        desc: t("chatConfig.blindOverwriteDesc"),
        okTxt: t("chatConfig.blindOverwriteOk"),
        canelTxt: t("cancel", { ns: "bs" }),
        onOk(next) {
          resolve(true);
          next();
        },
        // Fires on every close path (cancel button, X, overlay); the
        // promise already settled when Ok was taken, so this is a no-op
        // there and the cancel answer everywhere else.
        onClose() {
          resolve(false);
        },
      });
    });

  const handleSave = async () => {
    const { isValid, firstErrorRef } = validateForm();
    if (!isValid) {
      if (firstErrorRef?.current) {
        firstErrorRef.current.scrollIntoView({
          behavior: "smooth",
          block: "center",
          inline: "nearest",
        });

        setTimeout(() => {
          const input = firstErrorRef.current?.querySelector('input, textarea, [role="combobox"]');
          if (input) input.focus();
        }, 300);
      }
      return false;
    }

    if (!configMeta || configMeta.is_fallback) {
      const proceed = await confirmBlindOverwrite();
      if (!proceed) return false;
    }

    if (onBeforePersist) {
      const ok = await onBeforePersist();
      if (!ok) return false;
    }

    const dataToSave = {
      // Blank stays blank: the client falls back to its localized menu name.
      homeMenuDisplayName: await toStoredMenuName(formData.homeMenuDisplayName, "bench.home"),
      appCenterMenuDisplayName: await toStoredMenuName(formData.appCenterMenuDisplayName, "bench.appCenter"),
      sidebarIcon: formData.sidebarIcon,
      assistantIcon: formData.assistantIcon,
      welcomeMessage: formData.welcomeMessage.trim(),
      functionDescription: formData.functionDescription.trim(),
      inputPlaceholder: formData.inputPlaceholder.trim(),
      applicationCenterWelcomeMessage:
        formData.applicationCenterWelcomeMessage.trim() || t("chatConfig.appCenterWelcomePlaceholder"),
      applicationCenterDescription:
        formData.applicationCenterDescription.trim() || t("chatConfig.appCenterDescriptionPlaceholder"),
      customSystemPrompt: formData.customSystemPrompt,
      knowledgeBase: formData.knowledgeBase,
      fileUpload: formData.fileUpload,
      skillEntry: formData.skillEntry,
      tabDisplayName: formData.tabDisplayName ?? "",
      orgKbs: formData.orgKbs,
      recommendedApps: formData.recommendedApps || [],
      welcomeExamples: formData.welcomeExamples,
    };

    // F035: the merged task-mode fields persist to the legacy linsight
    // config endpoint; linsight_entry / tools round-trip untouched (the
    // entry toggle moved to role menus, tools share the daily pool).
    const linsightToSave = {
      linsight_entry: formData.linsightConfig.linsight_entry ?? true,
      input_placeholder: formData.linsightConfig.input_placeholder?.trim() || "",
      tools: formData.linsightConfig.tools || [],
      tab_display_name: (formData.linsightConfig.tab_display_name || "").trim(),
    };

    await Promise.all([setDailyConfigApi(dataToSave), setLinsiConfigApi(linsightToSave)]).then((res) => {
      if (res) {
        setConfigMeta({
          inherited_from_root: false,
          has_override: true,
        });
        notification.open({ type: "success", description: String(t("chatConfig.saveSuccess") ?? "") });
        reloadConfig();
      }
    });

    return true;
  };

  return {
    formData,
    errors,
    setFormData,
    setErrors,
    configMeta,
    handleInputChange,
    handleMenuNameChange,
    handleLinsightChange,
    toggleFeature,
    handleSave,
  };
};
