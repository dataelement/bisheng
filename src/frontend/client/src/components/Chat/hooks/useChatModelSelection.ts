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

  // A new daily conversation starts on the employee's default model (or the company
  // default while the employee has set none); existing conversations are unaffected.
  const { state: defaultModelState } = useDefaultModel();
  const newDaily = conversationId === "new" && modelMode === "daily";
  const listed = bsConfig?.models as ChatModelOption[] | undefined;
  const models = useMemo(() => {
    const all = listed || [];
    return newDaily ? usableChatModels(all, defaultModelState, confirmedModels) : all;
  }, [newDaily, listed, defaultModelState, confirmedModels]);

  const { persistPick: persistModelPick } = useChatModelResolution({
    userId: user?.id,
    conversationId,
    mode: modelMode,
    models,
    draftIdentity,
    ...(newDaily && defaultModelState ? newChatDefaults(defaultModelState) : { adminDefaultId: adminDefaultModelId }),
    serverModelId: taskConversationModelId,
    ready: !!bsConfig?.models?.length && !!user?.id,
    onResolved: handleModelResolved,
  });

  // The picker writes both the conversation record and the user-level default,
  // so this conversation keeps the choice and the next new one inherits it.
  const handleModelChange = useCallback(
    (val: string | number) => {
      const model = bsConfig?.models?.find(
        (m: ChatModelOption) => String(m.id) === String(val),
      );
      persistModelPick(val);
      setChatModel({
        id: Number(val),
        name: model?.displayName || "",
        manual: true,
        mode: modelMode,
      });
    },
    [bsConfig, persistModelPick, setChatModel, modelMode],
  );

  // AiModelSelect repairing an invalid value is NOT a user pick — never persist it.
  const handleModelAutoChange = useCallback(
    (val: string | number) => {
      const model = bsConfig?.models?.find(
        (m: ChatModelOption) => String(m.id) === String(val),
      );
      setChatModel((prev) => ({
        id: Number(val),
        name: model?.displayName || prev.name || "",
        manual: prev.manual ?? false,
        mode: prev.mode,
      }));
    },
    [bsConfig, setChatModel],
  );

  return { handleModelChange, handleModelAutoChange };
}
