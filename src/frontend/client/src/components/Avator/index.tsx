import { Colored } from "bisheng-icons";
import type { ComponentType } from "react";
import { cn } from "~/utils"
import { SkillIcon } from "~/components/ui/icon/SkillIcon";

interface AppAvatorProps {
    id?: string | number;
    flowType?: string | number;
    url?: string;
    className?: string;
    iconClassName?: string;
}

// One coloured app icon per kind (bisheng-icons ≥0.2.41). The icon IS the tile:
// its shape and brand colour are baked in, so it needs neither a tinted box nor
// a background of its own — 5 assistant, 10 workflow, 35 hosted application.
const FLOW_ICON: Record<number, ComponentType<{ className?: string }>> = {
    5: Colored.AssistantApp,
    10: Colored.WorkflowApp,
    35: Colored.VibeApp,
};

export default function AppAvator({ flowType = '', url = '', className = '', iconClassName = 'size-4' }: AppAvatorProps) {
    if (url) return <img src={__APP_ENV__.BASE_URL + url} className={cn(`size-6 rounded-sm object-cover`, className)} />

    const flow = Number(flowType);
    const FlowIcon = FLOW_ICON[flow];
    if (FlowIcon) return <FlowIcon className={cn('size-6 shrink-0', className)} />;

    // Skill (flow_type 1) keeps its own glyph tile. An unseen kind falls back to
    // the assistant reading — a wrong icon, never an error.
    if (flow === 1) {
        return (
            <div className={cn("size-5 min-w-5 rounded-md bg-tag-skill-tint text-tag-skill flex justify-center items-center", className)}>
                <SkillIcon className={iconClassName} />
            </div>
        );
    }

    return <Colored.AssistantApp className={cn('size-6 shrink-0', className)} />;
};
