import { Skeleton, SkeletonGroup } from "@bisheng/ui";
import { useClientLayout } from "~/hooks/useClientEnvironment";

interface ConversationSkeletonProps {
  label: string;
  readOnly: boolean;
}

export function ConversationSkeleton({ label, readOnly }: ConversationSkeletonProps) {
  const { identity, prefersMobileLayout } = useClientLayout();

  return (
    <SkeletonGroup label={label} className="dsh-chat-column overflow-hidden">
      {!prefersMobileLayout && !identity.capabilities.hasHostChatHeader && (
        <div className="dsh-chat-header items-center">
          <Skeleton width={160} height={14} />
        </div>
      )}
      <div className="dsh-chat-message-scroll min-h-0 flex-1 overflow-hidden">
        <div className="dsh-chat-content flex flex-col gap-4">
          {["60%", "80%", "45%"].map((width) => (
            <div key={width} className="flex flex-col gap-3 py-1.5">
              <Skeleton />
              <Skeleton />
              <Skeleton width={width} />
            </div>
          ))}
        </div>
      </div>
      {!readOnly && (
        <div className="dsh-chat-composer-seat">
          <div className="dsh-chat-input-shell pb-1">
            <div className="dsh-chat-composer flex flex-col">
              <div className="flex h-9 items-center px-4"><Skeleton width="30%" /></div>
              <div className="dsh-composer-toolbar flex items-center !px-4"><Skeleton width={96} /></div>
            </div>
          </div>
        </div>
      )}
    </SkeletonGroup>
  );
}
