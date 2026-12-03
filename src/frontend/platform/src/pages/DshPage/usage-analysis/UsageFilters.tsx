import { Button, Checkbox, Input } from '@bisheng/ui'
import { Outlined } from 'bisheng-icons'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { LazyDepartmentTree } from '@/components/bs-comp/department/LazyDepartmentTree'
import { useLazyDepartmentTree } from '@/components/bs-comp/department/useLazyDepartmentTree'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/bs-ui/popover'
import type { DepartmentScope } from '@/controllers/API/dshUsageAnalytics'
import type { DepartmentTreeNode } from '@/types/api/department'
import { livePeriod, usageCalendarWindow, type CalendarPeriod, type PeriodPreset } from './livePeriod'

const presets = [
    ['today', 'today'], ['yesterday', 'yesterday'], ['7d', '7'], ['14d', '14'],
    ['30d', '30'], ['month', 'thisMonth'], ['lastMonth', 'lastMonth'],
] as const

export function useUsagePeriod() {
    const [preset, setPreset] = useState<PeriodPreset>('7d')
    const [period, setPeriod] = useState(() => livePeriod('7d'))
    return { period, preset, update(next: CalendarPeriod, option: PeriodPreset) {
        setPeriod(next)
        setPreset(option)
    } }
}

export function UsagePeriodFilter({ time, label, onChange }: {
    time: ReturnType<typeof useUsagePeriod>; label?: string; onChange?: () => void
}) {
    const { t } = useTranslation('usageAnalysis')
    const [open, setOpen] = useState(false)
    const [draft, setDraft] = useState(time.period)
    const today = livePeriod('today').end
    const ready = Boolean(usageCalendarWindow(draft) && draft.end <= today)
    const title = label ?? t('period')
    const preset = presets.find(([option]) => option === time.preset)
    const labelText = preset ? t('days' + preset[1]) :
        time.period.start === time.period.end ? time.period.start : time.period.start + ' – ' + time.period.end
    function apply(period: CalendarPeriod, preset: PeriodPreset) {
        time.update(period, preset)
        onChange?.()
        setOpen(false)
    }
    return <Popover open={open} onOpenChange={(next) => { if (next) setDraft(time.period); setOpen(next) }}>
        <PopoverTrigger asChild>
            <Button variant="outlined" color="default" className="usage-period-select" aria-label={title + ' · ' + labelText}>
                <Outlined.Calendar aria-hidden="true" />{labelText}<Outlined.Down aria-hidden="true" />
            </Button>
        </PopoverTrigger>
        <PopoverContent align="end" sideOffset={6} className="usage-period-popover" aria-label={title}>
            <h3>{title}</h3>
            <div className="usage-period-presets">
                {presets.map(([value, key]) => <Button key={value} variant="outlined"
                    color={time.preset === value ? 'primary' : 'default'} size="small" aria-pressed={time.preset === value}
                    onClick={() => apply(livePeriod(value), value)}>{t('days' + key)}</Button>)}
            </div>
            <form className="usage-period-custom" onSubmit={(event) => {
                event.preventDefault()
                if (ready) apply(draft, 'custom')
            }}>
                <h4>{t('customPeriod')}</h4>
                <div className="usage-period-inputs">
                    <label>{t('startDate')}<Input type="date" required max={draft.end || today} value={draft.start}
                        onChange={(event) => setDraft({ ...draft, start: event.target.value })} /></label>
                    <label>{t('endDate')}<Input type="date" required min={draft.start} max={today} value={draft.end}
                        onChange={(event) => setDraft({ ...draft, end: event.target.value })} /></label>
                </div>
                <p className="usage-muted">{t(ready ? 'live.syncMode' : 'live.invalidPeriod')}</p>
                <Button type="submit" color="primary" size="small" disabled={!ready}>{t('applyPeriod')}</Button>
            </form>
        </PopoverContent>
    </Popover>
}

export type DepartmentSelection = { node: DepartmentTreeNode; mode: DepartmentScope['mode'] }

function inside(ancestor: DepartmentTreeNode, candidate: DepartmentTreeNode) {
    const path = ancestor.path?.replace(/\/$/, '')
    return candidate.id === ancestor.id || candidate.parent_id === ancestor.id ||
        Boolean(path && candidate.path?.startsWith(path + '/'))
}

export function departmentScopes(selected: DepartmentSelection[]): DepartmentScope[] | undefined {
    return selected.length ? selected.map(({ node, mode }) => ({ department_id: node.id, mode })) : undefined
}

export function UsageOrgFilter({ value, onChange, label, emptyLabel, compare, allowDirect }: {
    value: DepartmentSelection[]
    onChange: (value: DepartmentSelection[]) => void
    label?: string
    emptyLabel?: string
    compare?: boolean
    allowDirect?: boolean
}) {
    const { t } = useTranslation('usageAnalysis')
    const [open, setOpen] = useState(false)
    const [draft, setDraft] = useState(value)
    const ruleId = useId()
    const title = label ?? t('org')
    const all = emptyLabel ?? t('live.rootScope')
    const name = (choice: DepartmentSelection) => choice.mode === 'DIRECT'
        ? t('directOrg', { org: choice.node.name }) : choice.node.name
    const summary = (choices: DepartmentSelection[]) => choices.length > 1 ? t('orgSelection', { count: choices.length }) :
        choices.length ? name(choices[0]) : all
    return <Popover open={open} onOpenChange={(next) => { if (next) setDraft(value); setOpen(next) }}>
        <PopoverTrigger asChild>
            <Button variant="outlined" color="default" className="usage-org-trigger" aria-label={title + ' · ' + summary(value)}
                title={value.map(name).join(' / ') || undefined}>
                <span>{summary(value)}</span><Outlined.Down aria-hidden="true" />
            </Button>
        </PopoverTrigger>
        <PopoverContent align="end" sideOffset={6} className="usage-org-popover" aria-label={title}>
            <div className="usage-org-popover-head">
                <h3>{title}</h3>
                <p id={ruleId} className="usage-muted">{t(compare ? 'compareMultiHint' : 'orgTreeRule')}</p>
            </div>
            {open && <DepartmentChoices draft={draft} setDraft={setDraft} ruleId={ruleId} compare={compare}
                allowDirect={allowDirect} all={all} />}
            <div className="usage-org-popover-footer">
                <span className="usage-muted" aria-live="polite">{summary(draft)}</span>
                <Button size="small" color="primary" onClick={() => { onChange(draft); setOpen(false) }}>{t('applyOrg')}</Button>
            </div>
        </PopoverContent>
    </Popover>
}

function DepartmentChoices({ draft, setDraft, ruleId, compare, allowDirect, all }: {
    draft: DepartmentSelection[]; setDraft: (value: DepartmentSelection[]) => void
    ruleId: string; compare?: boolean; allowDirect?: boolean; all: string
}) {
    const { t } = useTranslation('usageAnalysis')
    const controller = useLazyDepartmentTree({ autoExpandRoots: true })
    function choice(node: DepartmentTreeNode, mode: DepartmentScope['mode']) {
        const chosen = draft.some((entry) => entry.node.id === node.id && entry.mode === mode)
        const blocked = !chosen && (draft.length >= 200 || (!compare && draft.some((entry) =>
            (entry.mode === 'SUBTREE' && inside(entry.node, node)) || (mode === 'SUBTREE' && inside(node, entry.node)))))
        return {
            chosen, blocked, toggle: () => {
                if (blocked) return
                setDraft(chosen ? draft.filter((entry) => entry.node.id !== node.id || entry.mode !== mode) :
                    [...draft, { node, mode }])
            },
        }
    }
    return <div className="usage-org-tree">
        {!compare && <Checkbox size="small" label={all} checked={!draft.length}
            wrapperClassName="usage-org-check" onCheckedChange={() => setDraft([])} />}
        <LazyDepartmentTree controller={controller}
            isRowDisabled={(node) => choice(node, 'SUBTREE').blocked}
            onSelect={(node) => choice(node, 'SUBTREE').toggle()}
            renderRowPrefix={(node) => {
                const { chosen, blocked, toggle } = choice(node, 'SUBTREE')
                return <div onClick={(event) => event.stopPropagation()}>
                    <Checkbox size="small" aria-label={node.name} checked={chosen} disabled={blocked}
                        aria-describedby={blocked ? ruleId : undefined} onCheckedChange={toggle} />
                </div>
            }}
            renderRowSuffix={allowDirect ? (node) => {
                const { chosen, blocked, toggle } = choice(node, 'DIRECT')
                return <div onClick={(event) => event.stopPropagation()}>
                    <Checkbox size="small" label={t('live.direct')} aria-label={t('directOrg', { org: node.name })}
                        checked={chosen} disabled={blocked} aria-describedby={blocked ? ruleId : undefined}
                        onCheckedChange={toggle} />
                </div>
            } : undefined} />
    </div>
}
