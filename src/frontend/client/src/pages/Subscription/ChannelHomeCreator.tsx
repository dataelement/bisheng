import { UserAvatar } from "@bisheng/ui";

interface ChannelHomeCreatorProps {
    name?: string | null;
    avatar?: string | null;
}

export function ChannelHomeCreator({ name, avatar }: ChannelHomeCreatorProps) {
    const displayName = name?.trim();
    return (
        <span className="flex min-w-0 items-center gap-2">
            {displayName || avatar ? <UserAvatar className="size-4 shrink-0" name={displayName} src={avatar} fallbackClassName="text-caption-sm" /> : null}
            {displayName ? <span className="truncate">{displayName}</span> : null}
        </span>
    );
}
