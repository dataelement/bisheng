import { useTranslation } from "react-i18next";
import { ToolConfigButton, useToolGroup } from "./ToolConfigButton";

const CODE_TOOL_KEYS = ["bisheng_code_interpreter"];
const MODE_LABEL: Record<string, string> = {
    local: "tool:executionLocalLabel",
    container: "tool:executionContainerLabel",
    e2b: "tool:executionE2bLabel",
    lumicage: "tool:executionLumicageLabel",
};

/** The code executor mode stored in the tool group extra; ``local`` when unset or unreadable. */
export function currentMode(extra?: string): string {
    try {
        return JSON.parse(extra || "{}").type || "local";
    } catch {
        return "local";
    }
}

/** Step 5 (AC-12): the current execution mode, and the code-executor dialog with its connection test. */
export function StepCodeExec() {
    const { t } = useTranslation(["onboarding", "tool"]);
    const { group } = useToolGroup(CODE_TOOL_KEYS);
    const mode = currentMode(group?.extra);
    return (
        <div className="flex flex-col gap-4 rounded-xl border border-border-base bg-bg-page p-5" data-testid="onboarding-code-exec">
            <div>
                <div className="text-text-3 text-sm">{t("code.current")}</div>
                <div className="mt-1 font-medium" data-testid="onboarding-code-mode" data-mode={mode}>
                    {group ? t(MODE_LABEL[mode] ?? MODE_LABEL.local) : "—"}
                </div>
            </div>
            <p className="text-sm text-text-2">{t("code.hint")}</p>
            <div className="flex items-center gap-3">
                <ToolConfigButton toolKeys={CODE_TOOL_KEYS} testId="onboarding-code-configure" />
            </div>
        </div>
    );
}
