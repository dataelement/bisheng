import { createContext, Suspense, useContext, useLayoutEffect, useState, type ReactNode } from "react";
import { ConversationSkeleton } from "~/components/Chat/ConversationSkeleton";
import { useLocalize } from "~/hooks";

const PendingContext = createContext<((pending: boolean) => void) | null>(null);

function AppChatSkeleton({ readOnly }: { readOnly: boolean }) {
  const localize = useLocalize();
  return (
    <div className="dsh-chat-surface app-chat-surface">
      <ConversationSkeleton label={localize("dshChat.loadingConversation")} readOnly={readOnly} />
    </div>
  );
}

// Keep one skeleton mounted across the lazy route, entry redirect and history request.
export function AppChatLoadingBoundary({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState(false);
  return (
    <PendingContext.Provider value={setPending}>
      <Suspense fallback={<AppChatLoading />}>{children}</Suspense>
      {pending && <AppChatSkeleton readOnly={false} />}
    </PendingContext.Provider>
  );
}

export function AppChatLoading({ readOnly = false }: { readOnly?: boolean }) {
  const setPending = useContext(PendingContext);
  useLayoutEffect(() => {
    if (!setPending) return;
    setPending(true);
    return () => setPending(false);
  }, [setPending]);

  // Shared and standalone conversations do not use the workspace route boundary.
  return setPending ? null : <AppChatSkeleton readOnly={readOnly} />;
}
