import { Button } from "@bisheng/ui";
import { useCallback, useEffect, useRef, useState } from "react";
import { NotificationSeverity } from "~/common";
import { useToastContext } from "~/Providers";
import { useRunStore } from "~/store/runStore";
import { copyText } from "~/utils";
import { exportChatSnapshot, recordChatSample, useChatDiagnosticsEnabled } from "~/utils/chatDiagnostics";
import type { ChatViewModel } from "./ChatView";

function downloadSnapshot(json: string) {
  const link = document.createElement("a");
  const url = URL.createObjectURL(new Blob([json], { type: "application/json" }));
  link.href = url;
  link.download = `chat-diagnostics-${Date.now()}.json`;
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }
}

export function useChatDiagnostics(model: ChatViewModel) {
  const enabled = useChatDiagnosticsEnabled() && !model.shareToken;
  const { showToast } = useToastContext();
  const { t, conversationId, activeConvoId, isLoading, isStreaming, historyError, chatContainerRef } = model;
  const messages = model.messages.length;
  const listed = model.listMessages.length;
  const current = useRef(model);
  const [saved, setSaved] = useState("");
  useEffect(() => {
    current.current = model;
  });

  const capture = useCallback((event: "change" | "sample" | "save") => {
    const view = current.current;
    const run = useRunStore.getState().conversations[view.activeConvoId]?.run;
    recordChatSample(event, {
      routeId: view.conversationId, conversationId: view.activeConvoId,
      messages: view.messages.length, listed: view.listMessages.length,
      liveRows: view.listMessages.filter((row) => row.liveRunId !== undefined).length,
      loading: view.isLoading, streaming: view.isStreaming, historyError: !!view.historyError,
      runStatus: run?.status, thinkingSegments: run?.thinking.length, tools: run?.toolCalls.length,
    }, view.chatContainerRef.current);
  }, []);

  useEffect(() => {
    if (!enabled) {
      setSaved("");
      return;
    }
    capture("change");
    if (!isStreaming && !isLoading) return;
    const timer = window.setInterval(() => capture("sample"), 500);
    return () => window.clearInterval(timer);
  }, [enabled, conversationId, activeConvoId, isLoading, isStreaming, historyError, messages, listed, chatContainerRef, capture]);

  if (!enabled) return null;
  const handleSave = () => {
    capture("save");
    const json = exportChatSnapshot();
    setSaved(json);
    try {
      downloadSnapshot(json);
    } catch {
      showToast({ severity: NotificationSeverity.ERROR, message: t("chatDiagnostics.downloadFailed") });
    }
  };
  const handleCopy = async () => {
    try {
      await copyText(saved);
      showToast({ severity: NotificationSeverity.SUCCESS, message: t("com_ui_copied") });
    } catch {
      showToast({ severity: NotificationSeverity.ERROR, message: t("chatDiagnostics.copyFailed") });
    }
  };
  return (
    <div className="flex items-center justify-end gap-2">
      {saved && <Button type="button" size="small" variant="text" onClick={handleCopy}>
        {t("chatDiagnostics.copy")}
      </Button>}
      <Button type="button" size="small" variant="outlined" onClick={handleSave}>
        {t("chatDiagnostics.save")}
      </Button>
    </div>
  );
}
