import { DropdownItem, DropdownSeparator, Tag } from "@bisheng/ui"
import { useQuery } from "@tanstack/react-query"
import { Outlined } from "bisheng-icons"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { getOnboardingState } from "@/controllers/API/onboarding"
import { listRunsApi } from "@/controllers/API/selfcheck"

/**
 * Badge state for the avatar menu's 新手配置 / 系统自检 entries (F001 AC-03).
 * Only fetched for the global super admin: everyone else gets 28202 from both endpoints.
 */
export function useAdminSetupBadges(enabled: boolean) {
    const query = useQuery(
        ["selfcheck", "menu-badges"],
        async () => {
            const [state, runs] = await Promise.all([
                getOnboardingState(true).catch(() => null),
                listRunsApi(true).catch(() => []),
            ])
            return {
                setupUnfinished: state?.status === "pending" || state?.status === "skipped",
                checkRunning: runs.some((run) => run.status === "running"),
            }
        },
        { enabled },
    )
    return { badges: query.data, refresh: () => enabled && query.refetch() }
}

interface AdminSetupMenuItemsProps {
    badges?: { setupUnfinished: boolean; checkRunning: boolean }
}

/** Rendered only for the global super admin (AC-04); the caller decides. */
export function AdminSetupMenuItems({ badges }: AdminSetupMenuItemsProps) {
    const { t } = useTranslation()
    const navigate = useNavigate()
    return (
        <>
            <DropdownItem
                icon={<Outlined.Book />}
                data-testid="menu-setup-guide"
                onSelect={() => navigate("/onboarding")}
                shortcut={badges?.setupUnfinished ? <Tag size="small" color="danger">{t("menu.setupUnfinished")}</Tag> : undefined}
            >
                {t("menu.setupGuide")}
            </DropdownItem>
            <DropdownItem
                icon={<Outlined.ListSuccess />}
                data-testid="menu-system-check"
                onSelect={() => navigate("/system-check")}
                shortcut={badges?.checkRunning ? <Tag size="small" color="brand">{t("menu.checkRunning")}</Tag> : undefined}
            >
                {t("menu.systemCheck")}
            </DropdownItem>
            <DropdownSeparator />
        </>
    )
}
