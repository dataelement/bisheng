import { Button, Dropdown, DropdownChevron, DropdownGroup, DropdownItem } from "@bisheng/ui"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import type { RunListItem } from "@/controllers/API/selfcheck"
import { NS, formatTime, runPath, scopeLabel } from "./shared"

interface HistoryMenuProps {
    runs: RunListItem[]
    currentId?: number
}

/** Past reports, newest first; the backend keeps the latest 20 (AC-36). */
export function HistoryMenu({ runs, currentId }: HistoryMenuProps) {
    const { t } = useTranslation(NS)
    const navigate = useNavigate()

    const summary = (run: RunListItem) => {
        if (run.status === "running") return t("runStatus.running")
        const failed = run.counts ? run.counts.fail + run.counts.ops : 0
        const result = failed ? t("history.notPassed", { count: failed }) : t("history.allPassed")
        return run.status === "succeeded" ? result : `${t(`runStatus.${run.status}`)} · ${result}`
    }

    return (
        <Dropdown
            trigger="click"
            align="end"
            disabled={!runs.length}
            panelClassName="max-h-[420px] overflow-y-auto"
            menu={
                <DropdownGroup label={t("history.keep")}>
                    {runs.map((run) => (
                        <DropdownItem
                            key={run.id}
                            data-testid={`selfcheck-history-${run.id}`}
                            checked={run.id === currentId ? true : undefined}
                            onSelect={() => navigate(runPath(run.id))}
                        >
                            <span className="flex flex-col py-1">
                                <span>{`${formatTime(run.create_time)}  ${scopeLabel(run.scope, t)}`}</span>
                                <span className="text-xs text-text-3">{summary(run)}</span>
                            </span>
                        </DropdownItem>
                    ))}
                </DropdownGroup>
            }
        >
            <Button variant="outlined" color="default" data-testid="selfcheck-history">
                {t("history.button")}
                {runs.length > 0 && <span className="text-text-3">{runs.length}</span>}
                <DropdownChevron />
            </Button>
        </Dropdown>
    )
}
