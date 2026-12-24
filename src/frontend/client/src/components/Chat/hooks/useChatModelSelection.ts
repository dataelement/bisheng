import type { UseChatModelSelectionOptions } from "./chatSurfaceTypes";
import { useCallback, useMemo } from "react";
import {
  useChatModelResolution,
  type ChatModelOption,
} from "~/hooks/useChatModelResolution";
import { newChatDefaults, usableChatModels, useDefaultModel } from "~/hooks/useDefaultModel";

export function useChatModelSelection({
  conversationId,
  draftIdentity,
  confirmedModels,
  catalogUpdatedAt,
  bsConfig,
  user,
  setChatModel,
  modelMode,
  adminDefaultModelId,
  taskConversationModelId,
}: UseChatModelSelectionOptions) {
  const handleModelResolved = useCallback(
    (target: ChatModelOption, deliberate: boolean) => {
      setChatModel({
        id: Number(target.id),
        name: target.displayName || target.name || "",
        manual: deliberate,
        mode: modelMode,
      });
    },
    [setChatModel, modelMode],
  );

  // Daily chats share model availability. Only a new one adopts a changed default.
  const { state: defaultModelState, withdrawn } = useDefaultModel(catalogUpdatedAt ?? 0);
  const newDaily = conversationId === "new" && modelMode === "daily";
  const listed = bsConfig?.models;
  const models = useMemo(() => {
    const all = listed || [];
    return modelMode === "daily" ? usableChatModels(all, defaultModelState, confirmedModels, withdrawn) : all;
  }, [modelMode, listed, defaultModelState, confirmedModels, withdrawn]);

  const { persistPick: persistModelPick } = useChatModelResolution({
    userId: user?.id,
    conversationId,
    mode: modelMode,
    models,
    draftIdentity,
    ...(newDaily && defaultModelState ? newChatDefaults(defaultModelState) : { adminDefaultId: adminDefaultModelId }),
    serverModelId: taskConversationModelId,
    ready: !!models.length && !!user?.id,
    onResolved: handleModelResolved,
  });

  // A menu opened before a refresh can still report a withdrawn option.
  const handleModelChange = useCallback(
    (val: string | number, scope?: 'draft') => {
      const model = models.find((m) => String(m.id) === String(val));
      if (!model) return false;
      persistModelPick(model.id, scope);
      handleModelResolved(model, true);
      return true;
    },
    [models, persistModelPick, handleModelResolved],
  );

  // AiModelSelect repairing an invalid value is NOT a user pick — never persist it.
  const handleModelAutoChange = useCallback(
    (val: string | number) => {
      const model = models.find((m) => String(m.id) === String(val));
      if (!model) return;
      setChatModel((prev) => ({
        id: Number(model.id),
        name: model.displayName || prev.name || "",
        manual: prev.manual ?? false,
        mode: prev.mode,
      }));
    },
    [models, setChatModel],
  );

  return { models, handleModelChange, handleModelAutoChange };
}
