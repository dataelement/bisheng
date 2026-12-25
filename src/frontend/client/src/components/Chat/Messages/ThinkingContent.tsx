import { ThinkingContent as SharedContent, type ThinkingContentProps } from "@bisheng/chat/steps";
import { ClientChatHost } from "../ClientChatHost";

export default function ThinkingContent(props: ThinkingContentProps) {
  return <ClientChatHost><SharedContent {...props} /></ClientChatHost>;
}
