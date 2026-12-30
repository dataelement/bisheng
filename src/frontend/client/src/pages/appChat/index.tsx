// @ts-strict-ignore
import { useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { isApiError } from "@bisheng/api-client";
import { useRecoilState, useRecoilValue, useSetRecoilState } from "recoil";
import { ChatMessageType, FlowData } from "~/@types/chat";
import { getAssistantDetailApi, getChatHistoryApi, getFlowApi } from "~/api/apps";
import { checkResourceAction } from "~/api/permission";
import { NotificationSeverity } from "~/common";
import { useToastContext } from "~/Providers";
import { useLocalize } from "~/hooks";
import store from "~/store";
import { AppChatLoading } from "./AppChatLoading";
import ChatView from "./ChatView";
import { closeAppChatWebSocket } from "./useWebsocket";
import { appConversationsState } from "./store/appSidebarAtoms";
import {
  chatApiVersionState,
  chatIdState,
  chatsState,
  currentChatState,
  runningState,
} from "./store/atoms";
import { showApiError } from "~/api/request";
import { Button, StateView, SystemMaintenanceIllustration } from "@bisheng/ui";
import { createAssistantRuntimeContext } from '~/api/assistantRuntime';

const API_VERSION = "v1";
export const enum FLOW_TYPES {
  WORK_FLOW = 10,
  ASSISTANT = 5,
  SKILL = 1,
}

export default function AppChat({
  chatId = "",
  flowId = "",
  shareToken = "",
  flowType = "",
  apiVersion = "",
  isGuestMode = false,
}) {
  const { conversationId: _cid, fid: _fid, type: _type } = useParams();
  const cid = _cid || chatId;
  const fid = _fid || flowId;
  const type = _type || flowType;
  const effectiveApiVersion = apiVersion || API_VERSION;
  const [readOnly] = useState(shareToken);
  const setApiVersion = useRecoilState(chatApiVersionState)[1];

  // Sync apiVersion so the chat helpers use the selected channel's WS URLs.
  useEffect(() => {
    setApiVersion(effectiveApiVersion as "v1" | "v2" | "v3");
    return () => {
      setApiVersion("v1");
    };
  }, [effectiveApiVersion, setApiVersion]);
  const [chats, setChats] = useRecoilState(chatsState);
  const [, setRunningState] = useRecoilState(runningState);
  const [, setChatId] = useRecoilState(chatIdState);
  const chatState = useRecoilValue(currentChatState);
  const [conversations, setConversations] = useRecoilState(appConversationsState);
  const setChatMobileHeader = useSetRecoilState(store.chatMobileHeaderState);
  const localize = useLocalize();
  const navigate = useNavigate();
  const location = useLocation();
  const { showToast } = useToastContext();
  const [loadError, setLoadError] = useState<unknown>(null);
  const [readyChatId, setReadyChatId] = useState("");
  const initRequestRef = useRef(0);

  const flow = chatState?.flow;
  const headerTitleForMobile = useMemo(() => {
    if (!cid) return localize("com_ui_new_chat");
    const activeConversation = conversations.find((item) => item.id === cid);
    return (
      [activeConversation?.title, flow?.name].map((item) => String(item || "").trim()).find(Boolean) ||
      localize("com_ui_new_chat")
    );
  }, [cid, conversations, flow?.name, localize]);

    // Both headers share eligibility from the conversation addressed by the route.
    const currentConversation = chats[cid];
    const canShareConversation = currentConversation?.flow?.can_share === true &&
        currentConversation.messages.some(message => message.category === 'question');

  // MobileNav still needs the shared header title before the flow reaches Recoil and mounts ChatView.
  useEffect(() => {
    if (!cid || !fid || !type) return;
    setChatMobileHeader({
      title: headerTitleForMobile,
      conversationId: cid,
      flowId: flow?.id || String(fid),
      flowType: Number(flow?.flow_type ?? type) || 15,
      readOnly: !!readOnly,
            hideShare: canShareConversation === false,
    });
    return () => setChatMobileHeader(null);
  }, [
    cid,
    fid,
    type,
    flow?.id,
    flow?.flow_type,
    headerTitleForMobile,
    readOnly,
        canShareConversation,
    setChatMobileHeader,
  ]);

  // console.log('[chatState] :>> ', chatState);
  // console.log('[runningState] :>> ', __);
  // Switch the active conversation.
  const init = async (requestId: number) => {
    if (!cid) return;
    const isCurrentRequest = () => initRequestRef.current === requestId;
    setLoadError(null);
    setReadyChatId("");

    let flowData: FlowData | null = null;
    let messages: ChatMessageType[] = [];
    const currentData = chats[cid];
    let error: { code: string; data: any } = { code: "", data: null };

    setChatId(cid!); // Switch the active conversation.

    const numericType = Number(type);
    const ensureAppVisibility = async (objectType: "workflow" | "assistant") => {
      if (shareToken || isGuestMode) return true;
      const permission = await checkResourceAction({
        resource_type: objectType,
        resource_id: fid!,
        action: "visible",
      });
      if (!isCurrentRequest()) return false;
      if (permission?.allowed) return true;
      showToast?.({
        message: localize("com_plugin_feature_no_access_toast"),
        severity: NotificationSeverity.WARNING,
      });
      navigate("/apps", { replace: true });
      return false;
    };

    if (numericType === FLOW_TYPES.WORK_FLOW && !(await ensureAppVisibility("workflow"))) return;
    if (numericType === FLOW_TYPES.ASSISTANT && !(await ensureAppVisibility("assistant"))) return;

    const history = [FLOW_TYPES.ASSISTANT, FLOW_TYPES.WORK_FLOW].includes(numericType)
      ? getChatHistoryApi({ flowId: fid, chatId: cid, flowType: type, shareToken, apiVersion: effectiveApiVersion })
      : Promise.resolve([]);

    if (currentData) {
      // Validate cached conversations before reconnecting a potentially deleted session.
      await history;
      if (!isCurrentRequest()) return;
      setReadyChatId(cid);
      return;
    }

    switch (numericType) {
      case FLOW_TYPES.SKILL:
        // Skill (flow_type=1) is not accessible via app chat — redirect to 404
        navigate("/404", { replace: true });
        return;
      case FLOW_TYPES.WORK_FLOW:
        // Fetch detail and chat history, skip global 403 redirect
        const [flowRes, msgRes] = await Promise.all([
          getFlowApi(fid!, effectiveApiVersion, shareToken, true),
          history,
        ]);

        messages = msgRes.reverse();
        flowData = { ...flowRes.data, isNew: !messages.length };
        break;
      case FLOW_TYPES.ASSISTANT:
        // Fetch assistant detail, skip global 403 redirect
        const [assistantRes, historyRes] = await Promise.all([
          getAssistantDetailApi(fid, shareToken, true, effectiveApiVersion),
          history,
        ]);

        messages = historyRes.reverse();
        flowData = { ...assistantRes.data, flow_type: FLOW_TYPES.ASSISTANT, isNew: !messages.length };
        if (effectiveApiVersion === 'v3' && !shareToken) {
          // Establish the HttpOnly guest nonce before the first WebSocket handshake.
          flowData.runtime_context = await createAssistantRuntimeContext(fid, effectiveApiVersion, messages.length ? cid : undefined);
        }
        break;
      default:
    }

    if (!isCurrentRequest()) return;
    setChats((prevChats) => ({
      ...prevChats,
      [cid]: {
        flow: flowData,
        messages,
        historyEnd: false,
      },
    }));

    if (shareToken) {
      error = { code: "", data: null };
    }
    // Update the current conversation state.
    // !!flow.data?.nodes.find(node => ["VariableNode", "InputFileNode"].includes(node.data.type))
    setRunningState((prev) => {
      return {
        ...prev,
        [cid]: {
          running: false,
          inputDisabled: error.code || numericType === FLOW_TYPES.WORK_FLOW,
          error,
          inputForm: numericType !== FLOW_TYPES.WORK_FLOW || null,
          showUpload: numericType === FLOW_TYPES.WORK_FLOW || numericType === FLOW_TYPES.ASSISTANT,
          showStop: false,
          guideWord: flowData?.guide_question,
          showReRun: false,
        },
      };
    });
    setReadyChatId(cid);
  };

  const handleInit = () => {
    const requestId = ++initRequestRef.current;
    void init(requestId).catch((cause) => {
      if (initRequestRef.current !== requestId) return;
      if (isApiError(cause) && cause.status_code === 13013) {
        closeAppChatWebSocket(cid);
        setChats((prev) => {
          const next = { ...prev };
          delete next[cid];
          return next;
        });
        setRunningState((prev) => {
          const next = { ...prev };
          delete next[cid];
          return next;
        });
        setConversations((prev) => prev.filter((conversation) => conversation.id !== cid));
        setChatId("");
        if (!shareToken && !isGuestMode && effectiveApiVersion === "v1") {
          showToast?.({ message: cause.message, severity: NotificationSeverity.WARNING });
          navigate(`/app/${fid}/${type}${location.search}`, {
            replace: true, state: { ...location.state, fromDelete: true },
          });
          return;
        }
      }
      setLoadError(cause);
      showApiError(cause);
    });
    return () => { initRequestRef.current++; };
  };
  useEffect(() => {
    return handleInit();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- Reload only when the request scope changes, not when cache or localization callbacks render.
  }, [cid, fid, type, effectiveApiVersion, shareToken, isGuestMode]);

  if (loadError) {
    const serverError = isApiError(loadError) && [loadError.httpStatus, loadError.status_code].some(
      (status) => status != null && status >= 500 && status < 600,
    );
    return (
      <div role="alert" className="h-full w-full overflow-auto">
        <StateView
          image={<SystemMaintenanceIllustration />}
          title={serverError ? localize("com_app.service_maintenance_title") : localize("com_list_load_failed")}
          description={serverError || !(loadError instanceof Error) ? localize("com_app.service_maintenance") : loadError.message}
          action={<Button type="button" onClick={handleInit}>{localize("com_ui_retry")}</Button>}
        />
      </div>
    );
  }

  if (!cid) return null;
  if (readyChatId !== cid || !chatState?.flow) {
    return <AppChatLoading readOnly={!!readOnly} />;
  }

  return (
    <ChatView
      data={chatState.flow}
      cid={cid}
      v={effectiveApiVersion}
      readOnly={readOnly}
      isGuestMode={isGuestMode}
      canShareConversation={canShareConversation}
    />
  );
}
