import { type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { ChatHostProvider, type ChatHost } from "@bisheng/chat/steps";
import { ChatErrorCard } from "~/components/ChatErrorCard";
import { MemorySearchHits } from "~/components/Memory/MemorySearchHits";
import { useLocalize } from "~/hooks";
import { useShowThinking } from "~/hooks/useShowThinking";
import { copyText } from "~/utils";
import { parseFailureInfo } from "~/utils/failureInfo";

const renderMemoryItems = (itemIds: string[]) => <MemorySearchHits itemIds={itemIds} />;
const renderFailure = (info: unknown) => {
  const failure = parseFailureInfo(info);
  return failure ? <ChatErrorCard failureInfo={failure} /> : null;
};

/** Gives the shared step rows and data answers this app's copy, preferences and cards. */
export function ClientChatHost({ children }: { children: ReactNode }) {
  const localize = useLocalize();
  const { i18n } = useTranslation();
  const showThinking = useShowThinking();
  const host: ChatHost = { localize, language: i18n?.language, showThinking, copyText, renderFailure, renderMemoryItems };
  return <ChatHostProvider value={host}>{children}</ChatHostProvider>;
}
