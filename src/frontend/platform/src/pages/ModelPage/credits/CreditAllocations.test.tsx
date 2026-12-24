import { render, screen, waitFor, within } from '@/test/test-utils'
import userEvent from '@testing-library/user-event'
import { toast } from '@bisheng/ui'
import { beforeEach, expect, it, vi } from 'vitest'
import type { SelectedSubject } from '@/components/bs-comp/permission/types'
import { getCreditRules, getPolicySubjects, saveCreditRule, type CreditRule } from '@/controllers/API/dshUnified'
import { getUserCredits } from '@/controllers/API/modelPricing'
import { CreditAllocations } from './CreditAllocations'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en-US' } }) }))
vi.mock('@/controllers/API/dshUnified', () => ({ getCreditRules: vi.fn(), getPolicySubjects: vi.fn(), saveCreditRule: vi.fn() }))
vi.mock('@/controllers/API/modelPricing', () => ({ getUserCredits: vi.fn() }))
vi.mock('@/utils/dshRequestError', () => ({ getDshRequestErrorKey: (reason: { key?: string }) => reason?.key ?? null }))
// The shared subject pickers are covered by their own tests; here each offers fixed choices.
const pick = vi.hoisted(() => (choices: SelectedSubject[]) =>
    ({ onChange, disabledIds = [] }: { onChange: (value: SelectedSubject[]) => void; disabledIds?: number[] }) =>
        <button type="button" data-disabled-ids={disabledIds.join(',')} onClick={() => onChange(choices)}>pick</button>)
vi.mock('@/components/bs-comp/permission/SubjectSearchUser', () => ({
    SubjectSearchUser: pick([{ type: 'user', id: 31, name: 'Ada' }, { type: 'user', id: 32, name: 'Bob' }]),
}))
vi.mock('@/components/bs-comp/permission/SubjectSearchDepartment', () => ({ SubjectSearchDepartment: pick([]) }))
vi.mock('@/components/bs-comp/permission/SubjectSearchUserGroup', () => ({
    SubjectSearchUserGroup: pick([{ type: 'user_group', id: 51, name: 'Pilot' }]),
}))

const rule = (value: Partial<CreditRule>): CreditRule => ({
    subject_type: 'USER', subject_id: 20, name: 'Carol', version: 1, enabled: true, monthly_credits: '500000', ...value,
})

beforeEach(() => {
    vi.clearAllMocks()
    vi.spyOn(toast, 'show').mockImplementation(() => '')
    vi.mocked(getCreditRules).mockResolvedValue([
        rule({}),
        rule({ subject_type: 'GROUP', subject_id: 51, name: 'Pilot', monthly_credits: '100' }),
        rule({ subject_type: 'GROUP', subject_id: 52, name: undefined, monthly_credits: '1.5', enabled: false }),
    ])
    vi.mocked(getPolicySubjects).mockResolvedValue([{ kind: 'GROUP', id: 51, name: 'Pilot', depth: 0 }])
    vi.mocked(saveCreditRule).mockImplementation(async (subject, value) =>
        ({ subject_type: subject.kind, subject_id: subject.id, ...value, version: value.version + 1 }))
    vi.mocked(getUserCredits).mockResolvedValue({ month: '2026-12', billing_timezone: 'Asia/Shanghai', reset_at: '2026-12-31T16:00:00Z',
        limit: '500000', used: '106113.38', remaining: '393886.62', unlimited: false })
})

it('offers user, department and user group views and no role view (AC-11)', async () => {
    render(<CreditAllocations />)
    expect(await screen.findByRole('radio', { name: 'dsh.byGroup' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'dsh.byUser' })).toBeChecked()
    expect(screen.queryByRole('radio', { name: 'dsh.byRole' })).toBeNull()
    expect(screen.getByText('dsh.creditsPage.ruleHelp')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'dsh.refresh' })).toBeNull()
})

it('formats every number with grouping and shows the month balance for users (AC-13, AC-14)', async () => {
    render(<CreditAllocations />)
    const row = (await screen.findByText('Carol')).closest('tr')!
    expect(within(row).getByText('500,000')).toBeInTheDocument()
    expect(await within(row).findByText('106,113.38')).toBeInTheDocument()
    expect(within(row).getByText('393,886.62')).toBeInTheDocument()
})

it('marks a deleted group, keeps only its disable toggle and lists disabled rules (AC-15, AC-29)', async () => {
    const user = userEvent.setup()
    render(<CreditAllocations />)
    await user.click(await screen.findByRole('radio', { name: 'dsh.byGroup' }))
    const deleted = screen.getByText('dsh.creditsPage.deletedGroup').closest('tr')!
    expect(within(deleted).getByText('dsh.unified.no')).toBeInTheDocument()
    expect(within(deleted).queryByRole('button', { name: 'dsh.unified.edit' })).toBeNull()
    expect(within(deleted).getByRole('button', { name: 'dsh.creditsPage.enable' })).toBeInTheDocument()
})

it('disables an allocation straight from its row (AC-16)', async () => {
    const user = userEvent.setup()
    render(<CreditAllocations />)
    const row = (await screen.findByText('Carol')).closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'dsh.creditsPage.disable' }))
    await waitFor(() => expect(saveCreditRule).toHaveBeenCalledWith({ kind: 'USER', id: 20 }, { version: 1, enabled: false, monthly_credits: '500000' }))
    expect(toast.show).toHaveBeenCalledWith({ type: 'success', message: 'dsh.creditsPage.disabledToast' })
})

it('filters users by name and keeps the header on an empty view (AC-14, AC-18)', async () => {
    const user = userEvent.setup()
    vi.mocked(getCreditRules).mockResolvedValue([rule({})])
    render(<CreditAllocations />)
    await user.type(await screen.findByRole('textbox', { name: 'dsh.unified.searchUser' }), 'zzz')
    expect(screen.queryByText('Carol')).toBeNull()
    expect(screen.getByText('dsh.creditsPage.noMatch')).toBeInTheDocument()
    await user.click(screen.getByRole('radio', { name: 'dsh.byDepartment' }))
    expect(screen.getByRole('columnheader', { name: 'dsh.unified.DEPARTMENT' })).toBeInTheDocument()
    expect(screen.getByText('dsh.creditsPage.empty')).toBeInTheDocument()
})

it('adds one allocation per picked group and closes with a toast (AC-19, AC-26)', async () => {
    const user = userEvent.setup()
    vi.mocked(getCreditRules).mockResolvedValue([])
    render(<CreditAllocations />)
    await user.click(await screen.findByRole('radio', { name: 'dsh.byGroup' }))
    await user.click(screen.getAllByRole('button', { name: 'dsh.unified.addCredits' })[0])
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByRole('tab', { name: 'subject.userGroup' })).toHaveAttribute('data-state', 'active')
    await user.click(within(dialog).getByRole('button', { name: 'pick' }))
    await user.click(within(dialog).getByRole('button', { name: 'dsh.unified.save' }))
    await waitFor(() => expect(saveCreditRule).toHaveBeenCalledWith({ kind: 'GROUP', id: 51 }, { version: 0, enabled: true, monthly_credits: '500' }))
    expect(toast.show).toHaveBeenCalledWith({ type: 'success', message: 'dsh.creditsPage.saved' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

it('keeps the saved subjects and lists the failed ones (AC-23)', async () => {
    const user = userEvent.setup()
    vi.mocked(getCreditRules).mockResolvedValue([])
    vi.mocked(saveCreditRule).mockImplementation(async (subject, value) => {
        if (subject.id === 32) throw { key: 'dsh.conflict' }
        return { subject_type: subject.kind, subject_id: subject.id, ...value, version: 1 }
    })
    render(<CreditAllocations />)
    await user.click(await screen.findByRole('button', { name: 'dsh.unified.addCredits' }))
    const dialog = screen.getByRole('dialog')
    await user.click(within(dialog).getByRole('button', { name: 'pick' }))
    await user.click(within(dialog).getByRole('button', { name: 'dsh.unified.save' }))
    const failure = await within(dialog).findByRole('alert')
    expect(failure).toHaveTextContent('Bob')
    expect(failure).not.toHaveTextContent('Ada')
    expect(saveCreditRule).toHaveBeenCalledTimes(2)
    expect(toast.show).not.toHaveBeenCalled()
    expect(within(dialog).getByText('dsh.unified.selectedSubjects')).toBeInTheDocument()
})

it('blocks out-of-range allowances (AC-25)', async () => {
    const user = userEvent.setup()
    render(<CreditAllocations />)
    const row = (await screen.findByText('Carol')).closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'dsh.unified.edit' }))
    const input = screen.getByRole('textbox', { name: 'dsh.unified.monthlyCredits' })
    await user.clear(input)
    await user.type(input, '1000001')
    expect(screen.getByRole('alert')).toHaveTextContent('dsh.unified.creditRangeHint')
    expect(screen.getByRole('button', { name: 'dsh.unified.save' })).toBeDisabled()
})

it('locks objects that already have an allocation when adding (AC-20)', async () => {
    const user = userEvent.setup()
    render(<CreditAllocations />)
    await user.click(await screen.findByRole('button', { name: 'dsh.unified.addCredits' }))
    expect(within(screen.getByRole('dialog')).getByRole('button', { name: 'pick' })).toHaveAttribute('data-disabled-ids', '20')
})

it('edits only the allowance; the object stays fixed (AC-22)', async () => {
    const user = userEvent.setup()
    render(<CreditAllocations />)
    const row = (await screen.findByText('Carol')).closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'dsh.unified.edit' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText('Carol')).toBeInTheDocument()
    expect(within(dialog).queryByRole('tab')).toBeNull()
    expect(within(dialog).queryByRole('button', { name: 'pick' })).toBeNull()
    const input = within(dialog).getByRole('textbox', { name: 'dsh.unified.monthlyCredits' })
    await user.clear(input)
    await user.type(input, '600000')
    await user.click(within(dialog).getByRole('button', { name: 'dsh.unified.save' }))
    await waitFor(() => expect(saveCreditRule).toHaveBeenCalledWith({ kind: 'USER', id: 20 }, { version: 1, enabled: true, monthly_credits: '600000' }))
})
