import { DeepThinkingGroup as SharedGroup, type DeepThinkingGroupProps } from "@bisheng/chat/steps";
import { ClientChatHost } from "../ClientChatHost";

export default function DeepThinkingGroup(props: DeepThinkingGroupProps) {
  return <ClientChatHost><SharedGroup {...props} /></ClientChatHost>;
}
