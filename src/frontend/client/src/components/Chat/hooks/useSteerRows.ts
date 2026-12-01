import { useMemo } from "react";
import type { ChatMessage } from "~/api/chatApi";
import { useLinsightManager } from "~/hooks/useLinsightManager";
import { useRunStore } from "~/store/runStore";
import { splitSteerRows, type SteerRowSplit } from "../steerRows";

/**
 * The message list as shown, and the messages waiting to be read by the
 * deep-research run in progress (see `splitSteerRows`).
 */
export function useSteerRows(messages: ChatMessage[], conversationId: string): SteerRowSplit {
  const { linsightMap } = useLinsightManager();
  const queued = useRunStore((state) => state.conversations[conversationId]?.queuedMessages);
  return useMemo(
    () =>
      splitSteerRows(
        messages,
        (versionId) => {
          const info = linsightMap.get(versionId);
          if (!info) return null;
          // A reloaded turn keeps its session steps in the session pseudo task.
          const taskSteps = ((info.tasks as { history?: unknown[] }[] | undefined) ?? []).flatMap(
            (task) => task?.history ?? [],
          );
          return [...(info.sessionSteps ?? []), ...taskSteps];
        },
        queued,
      ),
    [messages, linsightMap, queued],
  );
}
