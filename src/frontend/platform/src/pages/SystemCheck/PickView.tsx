import { Button, Checkbox, Tag, cn, toast } from "@bisheng/ui"
import { useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { showApiError } from "@/controllers/request"
import { type CheckGroup, type CheckGroups, type RunListItem, startRunApi } from "@/controllers/API/selfcheck"
import { HistoryMenu } from "./HistoryMenu"
import { NS, estMinutes, runPath } from "./shared"

const RUN_IN_PROGRESS = 28201

const STATE_TAG = { on: "brand", off: "default", needs_judgement: "warning" } as const

interface PickViewProps {
    groups: CheckGroups
    runs: RunListItem[]
}

/** Scope picker (AC-16, AC-48): the required card, then the optional groups with their detected state. */
export function PickView({ groups, runs }: PickViewProps) {
    const { t } = useTranslation(NS)
    const navigate = useNavigate()
    const [selected, setSelected] = useState<Set<string>>(new Set())
    const [opened, setOpened] = useState<string | null>(null)
    const [starting, setStarting] = useState(false)

    // Groups detected as on start checked; the rest start unchecked (AC-48).
    useEffect(() => {
        setSelected(new Set(groups.groups.filter((group) => group.state === "on").map((group) => group.key)))
    }, [groups])

    const chosen = groups.groups.filter((group) => selected.has(group.key))
    const count = groups.required.item_count + chosen.reduce((sum, group) => sum + group.item_count, 0)
    const seconds = groups.required.est_seconds + chosen.reduce((sum, group) => sum + group.est_seconds, 0)

    const toggle = (key: string, on: boolean) =>
        setSelected((prev) => {
            const next = new Set(prev)
            if (on) next.add(key)
            else next.delete(key)
            return next
        })

    const handleStart = async () => {
        setStarting(true)
        try {
            const run = await startRunApi(chosen.map((group) => group.key))
            navigate(runPath(run.run_id))
        } catch (error) {
            // AC-19: a run is already going; open it instead of starting another.
            const running = (error as { status_code?: number; data?: { run_id?: number } })
            if (running?.status_code === RUN_IN_PROGRESS && running.data?.run_id) {
                toast.show({ type: "info", message: t("pick.alreadyRunning") })
                navigate(runPath(running.data.run_id))
            } else {
                showApiError(error)
            }
        } finally {
            setStarting(false)
        }
    }

    return (
        <div className="pb-24">
            <div className="flex items-start gap-4">
                <div className="flex-1">
                    <h1 className="text-xl font-semibold text-text-1">{t("title")}</h1>
                    <p className="mt-1 text-sm text-text-3">{t("intro")}</p>
                </div>
                <HistoryMenu runs={runs} />
            </div>

            <div className="mt-6 flex gap-3 rounded-xl border border-blue-500 bg-blue-50 p-4" data-testid="selfcheck-required">
                <Checkbox checked disabled aria-label={t("scope.required")} className="mt-0.5" />
                <div className="flex flex-col gap-1">
                    <span className="flex items-center gap-2 font-medium text-text-1">
                        {t("scope.required")}
                        <Tag size="small" color="brand">{t("pick.requiredTag")}</Tag>
                    </span>
                    <span className="text-sm text-text-2">{t("pick.requiredIntro")}</span>
                    <span className="text-sm text-text-3">
                        {`${t("itemCount", { count: groups.required.item_count })} · ${t("minutes", { count: estMinutes(groups.required.est_seconds) })}`}
                    </span>
                </div>
            </div>

            <div className="mt-6 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <h3 className="font-medium text-text-1">{t("pick.optionalTitle")}</h3>
                <span className="text-sm text-text-3">{t("pick.optionalHint")}</span>
            </div>
            <div className="mt-3 grid grid-cols-1 items-start gap-3 lg:grid-cols-2 2xl:grid-cols-3">
                {groups.groups
                    .filter((group) => group.item_count > 0)
                    .map((group) => (
                        <GroupTile
                            key={group.key}
                            group={group}
                            checked={selected.has(group.key)}
                            open={opened === group.key}
                            onCheckedChange={(on) => toggle(group.key, on)}
                            onToggleOpen={() => setOpened(opened === group.key ? null : group.key)}
                        />
                    ))}
            </div>

            <div className="sticky bottom-0 -mx-6 mt-6 flex items-center gap-4 border-t border-border-base bg-background-main-content px-6 py-3">
                <span className="text-sm text-text-2" data-testid="selfcheck-selected-total">
                    {t("pick.selected", { count, minutes: estMinutes(seconds) })}
                </span>
                <span className="flex-1" />
                <Button loading={starting} onClick={handleStart} data-testid="selfcheck-start">
                    {t("pick.start")}
                </Button>
            </div>
        </div>
    )
}

interface GroupTileProps {
    group: CheckGroup
    checked: boolean
    open: boolean
    onCheckedChange: (checked: boolean) => void
    onToggleOpen: () => void
}

function GroupTile({ group, checked, open, onCheckedChange, onToggleOpen }: GroupTileProps) {
    const { t } = useTranslation(NS)
    const id = `selfcheck-group-${group.key}`
    return (
        <div
            className={cn(
                "flex gap-3 rounded-xl border border-border-base p-4",
                checked && "border-blue-500 bg-blue-50",
                !checked && group.state === "off" && "opacity-80",
            )}
            data-testid={id}
        >
            <Checkbox id={id} checked={checked} onCheckedChange={(value) => onCheckedChange(value === true)} className="mt-0.5" />
            <div className="flex min-w-0 flex-1 flex-col gap-1">
                <label htmlFor={id} className="flex cursor-pointer items-center gap-2 font-medium text-text-1">
                    {group.name}
                    <Tag size="small" color={STATE_TAG[group.state]}>{t(`pick.state.${group.state}`)}</Tag>
                </label>
                <span className="text-sm text-text-2">{group.intro}</span>
                <span className="text-sm text-text-3">
                    {[group.basis, t("itemCount", { count: group.item_count }), t("minutes", { count: estMinutes(group.est_seconds) })]
                        .filter(Boolean)
                        .join(" · ")}
                </span>
                <Button
                    variant="link"
                    color="primary"
                    size="small"
                    className="self-start px-0"
                    aria-expanded={open}
                    onClick={onToggleOpen}
                >
                    {open ? t("pick.hideItems") : t("pick.showItems")}
                </Button>
                {open && (
                    <ul className="ml-4 list-disc text-sm text-text-2">
                        {group.items.map((item) => (
                            <li key={item.id}>{item.name}</li>
                        ))}
                    </ul>
                )}
            </div>
        </div>
    )
}
