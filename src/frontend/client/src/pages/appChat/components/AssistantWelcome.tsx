import type { ComponentProps } from "react";
import { AssistantWelcome as SharedWelcome } from "@bisheng/chat/steps";
import { ClientChatMarkdown } from "./ClientChatMarkdown";

/** The shared opening with this app's Markdown. */
export function AssistantWelcome(props: Omit<ComponentProps<typeof SharedWelcome>, "renderMarkdown">) {
  return <SharedWelcome {...props} renderMarkdown={(content) => <ClientChatMarkdown content={content} />} />;
}
