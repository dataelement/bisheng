import { Button, Checkbox, Tag, type TagColor, TooltipProvider, cn, toast } from "@bisheng/ui"
import { Outlined } from "bisheng-icons"
import { type ReactNode, useEffect, useState } from "react"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { showApiError } from "@/controllers/request"
import { type CheckGroups, type CheckItemBase, type RunListItem, startRunApi } from "@/controllers/API/selfcheck"
import { ClippedText } from "./ClippedText"
import { HistoryMenu } from "./HistoryMenu"
import { groupByDomain } from "./reportSections"
import { LIST_FRAME, NS, ROW_HEIGHT, ROW_TONE, estMinutes, runPath, selectionTotal } from "./shared"

const RUN_IN_PROGRESS = 28201

const STATE_TAG = { on: "brand", off: "default", needs_judgement: "warning" } as const

interface PickViewProps {
    groups: CheckGroups
    runs: RunListItem[]
}

/** Scope picker (AC-16, AC-48): one table, the required checks first, then the optional groups with their detected state. */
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
    const { count, seconds } = selectionTotal(groups, selected)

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

    const toggleOpen = (key: string) => setOpened(opened === key ? null : key)
    const optional = groups.groups.filter((group) => group.item_count > 0)

    return (
        <TooltipProvider>
            <div className="flex items-center gap-4">
                <p className="min-w-0 flex-1 text-sm text-text-2">{t("intro")}</p>
                <HistoryMenu runs={runs} />
            </div>

            <div className={cn("mt-4 overflow-x-auto", LIST_FRAME)}>
                <table className="w-full min-w-[720px] table-fixed text-left text-sm">
                    <colgroup>
                        <col className="w-12" />
                        <col className="w-40" />
                        <col />
                        <col className="w-32" />
                        <col className="w-16" />
                        <col className="w-28" />
                        <col className="w-16" />
                    </colgroup>
                    <thead className="bg-fill-1 text-text-2">
                        <tr className="h-11 [&>th]:px-2 [&>th]:font-medium">
                            <th><span className="sr-only">{t("pick.columns.select")}</span></th>
                            <th>{t("pick.columns.name")}</th>
                            <th>{t("pick.columns.covers")}</th>
                            <th>{t("pick.columns.state")}</th>
                            <th className="text-right">{t("pick.columns.count")}</th>
                            <th className="text-right">{t("pick.columns.minutes")}</th>
                            <th><span className="sr-only">{t("pick.showItems")}</span></th>
                        </tr>
                    </thead>
                    <tbody>
                        <ScopeRow
                            rowKey="required"
                            testId="selfcheck-required"
                            tone={ROW_TONE[0]}
                            name={t("scope.required")}
                            intro={t("pick.requiredIntro")}
                            tag={{ color: "brand", text: t("pick.requiredTag") }}
                            itemCount={groups.required.item_count}
                            seconds={groups.required.est_seconds}
                            items={groups.required.items}
                            checked
                            open={opened === "required"}
                            onToggleOpen={() => toggleOpen("required")}
                        />
                        <tr>
                            <th colSpan={7} scope="rowgroup" className="border-y border-border-base px-4 py-2.5 font-normal text-text-3">
                                <span className="mr-3 font-medium text-text-1">{t("pick.optionalTitle")}</span>
                                {t("pick.optionalHint")}
                            </th>
                        </tr>
                        {optional.map((group, index) => (
                            <ScopeRow
                                key={group.key}
                                rowKey={group.key}
                                testId={`selfcheck-group-${group.key}`}
                                tone={ROW_TONE[index % 2]}
                                name={group.name}
                                intro={group.intro}
                                basis={group.basis}
                                tag={{ color: STATE_TAG[group.state], text: t(`pick.state.${group.state}`) }}
                                itemCount={group.item_count}
                                seconds={group.est_seconds}
                                items={group.items}
                                checked={selected.has(group.key)}
                                onCheckedChange={(on) => toggle(group.key, on)}
                                open={opened === group.key}
                                onToggleOpen={() => toggleOpen(group.key)}
                            />
                        ))}
                    </tbody>
                </table>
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
        </TooltipProvider>
    )
}

interface ScopeRowProps {
    rowKey: string
    testId: string
    tone: string
    name: string
    intro: string
    basis?: string | null
    tag: { color: TagColor; text: string }
    itemCount: number
    seconds: number
    items: CheckItemBase[]
    checked: boolean
    /** Omitted for the required checks: their box stays checked and locked. */
    onCheckedChange?: (checked: boolean) => void
    open: boolean
    onToggleOpen: () => void
}

/** One line per scope; a click on the row selects it, the chevron shows the rest. */
function ScopeRow(props: ScopeRowProps) {
    const { t } = useTranslation(NS)
    const { rowKey, name, tone, checked, onCheckedChange, open } = props
    const detailId = `selfcheck-detail-${rowKey}`
    return (
        <>
            <tr
                className={cn(ROW_HEIGHT, tone, "[&>td]:px-2", onCheckedChange && "cursor-pointer hover:bg-fill-2")}
                onClick={() => onCheckedChange?.(!checked)}
                data-testid={props.testId}
            >
                <td className="!pl-4" onClick={(event) => event.stopPropagation()}>
                    <Checkbox
                        id={props.testId}
                        checked={checked}
                        disabled={!onCheckedChange}
                        onCheckedChange={(value) => onCheckedChange?.(value === true)}
                        aria-label={name}
                    />
                </td>
                <td className="font-medium text-text-1"><ClippedText>{name}</ClippedText></td>
                <td className="text-text-2"><ClippedText>{props.intro}</ClippedText></td>
                <td><Tag size="small" dot color={props.tag.color}>{props.tag.text}</Tag></td>
                <td className="text-right tabular-nums text-text-2">{props.itemCount}</td>
                <td className="text-right tabular-nums text-text-2">{estMinutes(props.seconds)}</td>
                <td className="!pr-4 text-right" onClick={(event) => event.stopPropagation()}>
                    <Button
                        variant="text"
                        color="default"
                        iconOnly
                        aria-label={`${open ? t("pick.hideItems") : t("pick.showItems")}: ${name}`}
                        aria-expanded={open}
                        aria-controls={open ? detailId : undefined}
                        onClick={props.onToggleOpen}
                    >
                        <Outlined.Down className={cn("transition-transform motion-reduce:transition-none", open && "rotate-180")} />
                    </Button>
                </td>
            </tr>
            {open && (
                <tr id={detailId} className={tone}>
                    <td />
                    <td colSpan={6} className="px-2 pb-5 pr-4 pt-2">
                        <dl className="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-2 text-text-2">
                            <Detail label={t("pick.columns.covers")}>{props.intro}</Detail>
                            {props.basis && <Detail label={t("pick.basis")}>{props.basis}</Detail>}
                            <Detail label={t("pick.showItems")}><CheckNames items={props.items} byDomain={!onCheckedChange} /></Detail>
                        </dl>
                    </td>
                </tr>
            )}
        </>
    )
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
    return (
        <>
            <dt className="text-text-3">{label}</dt>
            <dd className="min-w-0">{children}</dd>
        </>
    )
}

/** Check names in columns. The required scope is long, so it is split by domain; an optional group is one short list. */
function CheckNames({ items, byDomain }: { items: CheckItemBase[]; byDomain: boolean }) {
    const domains = byDomain ? groupByDomain(items) : [{ domain: "", items }]
    return (
        <div className="flex flex-col gap-4">
            {domains.map(({ domain, items: members }) => (
                <div key={domain}>
                    {domain && <div className="mb-1 font-medium text-text-1">{domain}</div>}
                    <ul className="grid grid-cols-2 gap-x-6 gap-y-1 xl:grid-cols-3">
                        {members.map((item) => (
                            <li key={item.id}>{item.name}</li>
                        ))}
                    </ul>
                </div>
            ))}
        </div>
    )
}
