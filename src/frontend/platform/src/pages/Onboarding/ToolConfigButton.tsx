import { Button } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useRef, type ComponentType, type RefAttributes } from "react";
import { useTranslation } from "react-i18next";
import { getToolsApi } from "@/controllers/API/tools";
import ToolSetUntyped from "@/pages/BuildPage/tools/ToolSet";

export interface ToolGroup {
    id: number;
    name: string;
    extra?: string;
    children?: { tool_key: string }[];
}

interface ToolSetHandle {
    edit: (item: ToolGroup) => void;
}

// ToolSet's props are untyped upstream; declare the surface the guide uses.
const ToolSet = ToolSetUntyped as unknown as ComponentType<
    { onChange: (saved?: { id?: number; extra?: string }) => void } & RefAttributes<ToolSetHandle>
>;

const TOOLS_KEY = ["onboarding", "tools"] as const;

/** The built-in tool group that contains one of `toolKeys`, as the tools page lists it. */
export function useToolGroup(toolKeys: string[]) {
    const query = useQuery<ToolGroup[]>({ queryKey: TOOLS_KEY, queryFn: () => getToolsApi("default") });
    const group = query.data?.find((item) => item.children?.some((child) => toolKeys.includes(child.tool_key)));
    return { group, loading: query.isInitialLoading, refetch: query.refetch };
}

interface ToolConfigButtonProps {
    toolKeys: string[];
    testId: string;
}

/** Opens the same configuration dialog as "Build → Tools" for a built-in tool (design decision 8). */
export function ToolConfigButton({ toolKeys, testId }: ToolConfigButtonProps) {
    const { t } = useTranslation("onboarding");
    const ref = useRef<ToolSetHandle>(null);
    const { group, loading, refetch } = useToolGroup(toolKeys);
    return (
        <>
            <Button variant="outlined" color="default" disabled={!group} loading={loading} onClick={() => group && ref.current?.edit(group)} data-testid={testId}>
                {t("tools.configure")}
            </Button>
            {!loading && !group && <span className="text-sm text-text-3">{t("tools.missing")}</span>}
            <ToolSet ref={ref} onChange={() => void refetch()} />
        </>
    );
}
