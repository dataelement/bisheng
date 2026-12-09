import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import userEvent from '@testing-library/user-event'
import { getUsersApi } from '@/controllers/API/user'
import { beforeEach, expect, it, vi } from 'vitest'
import { locationContext } from '@/contexts/locationContext'
import { ModelAccessDialog } from './ModelAccessDialog'
import { getModelVisibility, getPolicySubjects, saveModelVisibility } from '@/controllers/API/dshUnified'

const avatar = '/object/public/avatar/21/photo.png'
vi.mock('@/components/bs-icons/search', () => ({ SearchIcon: () => null }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))
vi.mock('@/controllers/API/dshUnified', () => ({ getModelVisibility: vi.fn(), getPolicySubjects: vi.fn(), saveModelVisibility: vi.fn() }))
vi.mock('@/controllers/API/user', () => ({ getUsersApi: vi.fn() }))
vi.mock('@/utils/dshRequestError', () => ({ getDshRequestErrorKey: () => 'dsh.conflict' }))
beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(getUsersApi).mockResolvedValue({ data: [{ user_id: 21, user_name: 'Ada', avatar }] as never, total: 1 })
    vi.mocked(getModelVisibility).mockResolvedValue({ version: 3, everyone: false, subjects: [] })
    vi.mocked(getPolicySubjects).mockResolvedValue([{ kind: 'DEPARTMENT', id: 10, name: 'Engineering', depth: 0 }, { kind: 'GROUP', id: 10, name: 'Reviewer', depth: 0 }])
})
it('saves visibility without sending a credit multiplier', async () => {
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={close} />)
    await user.click(await screen.findByRole('button', { name: 'dialog.tabGrant' }))
    const dialog = screen.getByRole('dialog', { name: 'dialog.tabGrant - Model' })
    await user.click(await within(dialog).findByText('Ada'))
    expect(within(dialog).getByAltText('')).toHaveAttribute('src', avatar)
    await user.click(within(dialog).getByRole('tab', { name: 'subject.department' }))
    await user.click(await within(dialog).findByText('Engineering'))
    await user.click(within(dialog).getByRole('tab', { name: 'subject.userGroup' }))
    await user.click(await within(dialog).findByText('Reviewer'))
    await user.click(within(dialog).getByRole('button', { name: 'dsh.unified.addToDraft' }))
    expect(saveModelVisibility).not.toHaveBeenCalled()
    expect(screen.getByText('Ada')).toBeVisible()
    expect(screen.getByAltText('')).toHaveAttribute('src', avatar)
    await user.click(screen.getByRole('tab', { name: 'subject.department' }))
    expect(screen.getByText('Engineering')).toBeVisible()
    await user.click(screen.getByRole('tab', { name: 'subject.userGroup' }))
    expect(screen.getByText('Reviewer')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'dsh.unified.save' }))
    await waitFor(() => expect(saveModelVisibility).toHaveBeenCalledWith(7, {
        version: 3, everyone: false, users: [{ value: 21, label: 'Ada', avatar }],
        subjects: [{ kind: 'USER', id: 21 }, { kind: 'DEPARTMENT', id: 10 }, { kind: 'GROUP', id: 10 }],
    }))
    await waitFor(() => expect(close).toHaveBeenCalledOnce())
})
it('keeps the loaded permission draft visible after a version conflict', async () => {
    vi.mocked(getModelVisibility).mockResolvedValue({ version: 3, everyone: false, subjects: [{ kind: 'GROUP', id: 10 }, { kind: 'USER', id: 21 }], users: [{ value: 21, label: 'Ada' }] })
    vi.mocked(saveModelVisibility).mockRejectedValue(new Error('conflict'))
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={close} />)
    await user.click(await screen.findByRole('button', { name: 'grant.remove Ada' }))
    await user.click(screen.getByRole('tab', { name: 'subject.userGroup' }))
    await user.click(screen.getByRole('button', { name: 'dsh.unified.save' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('dsh.conflict')
    expect(screen.getByText('Reviewer')).toBeVisible()
    expect(saveModelVisibility).toHaveBeenCalledWith(7, expect.objectContaining({ subjects: [{ kind: 'GROUP', id: 10 }] }))
    expect(close).not.toHaveBeenCalled()
})
it('discards a cancelled add dialog without changing the parent policy', async () => {
    const user = userEvent.setup()
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: 'dialog.tabGrant' }))
    const dialog = screen.getByRole('dialog', { name: 'dialog.tabGrant - Model' })
    await user.click(await within(dialog).findByText('Ada'))
    await user.click(within(dialog).getByRole('button', { name: 'dsh.unified.cancel' }))
    expect(screen.queryByText('Ada')).toBeNull()
    expect(screen.getByRole('button', { name: 'dsh.unified.save' })).toBeDisabled()
    expect(saveModelVisibility).not.toHaveBeenCalled()
})
it('everyone hides individual choices', async () => {
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />)
    fireEvent.click(await screen.findByRole('switch', { name: 'model:model.everyoneVisible' }))
    expect(screen.queryByLabelText('Engineering')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'dsh.unified.save' }))
    await waitFor(() => expect(saveModelVisibility).toHaveBeenCalledWith(7, { version: 3, everyone: true, subjects: [] }))
})

it('preserves the selected-member draft when the all-members switch collapses and expands it', async () => {
    vi.mocked(getModelVisibility).mockResolvedValue({ version: 3, everyone: false,
        subjects: [{ kind: 'USER', id: 21 }], users: [{ value: 21, label: 'Ada', avatar }] })
    const user = userEvent.setup()
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />)
    const toggle = await screen.findByRole('switch', { name: 'model:model.everyoneVisible' })
    expect(screen.getByText('Ada')).toBeVisible()
    expect(screen.getByAltText('')).toHaveAttribute('src', avatar)
    await user.click(toggle)
    expect(toggle).toBeChecked()
    expect(screen.queryByRole('region', { name: 'dsh.unified.selectedVisible' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'dialog.tabGrant' })).toBeNull()
    await user.click(toggle)
    expect(toggle).not.toBeChecked()
    expect(screen.getByText('Ada')).toBeVisible()
    expect(saveModelVisibility).not.toHaveBeenCalled()
})

it('saves an empty grant and explains that nobody can use the model', async () => {
    vi.mocked(getModelVisibility).mockResolvedValue({ version: 1, everyone: true, subjects: [] })
    const user = userEvent.setup()
    render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />)
    await user.click(await screen.findByRole('switch', { name: 'model:model.everyoneVisible' }))
    expect(screen.getByRole('note')).toHaveTextContent('dsh.unified.selectedVisibleEmptySingle')
    const save = screen.getByRole('button', { name: 'dsh.unified.save' })
    expect(save).toBeEnabled()
    await user.click(save)
    await waitFor(() => expect(saveModelVisibility).toHaveBeenCalledWith(7, { version: 1, everyone: false, subjects: [] }))
})
it('names the tenant only on a multi-tenant deployment', async () => {
    vi.mocked(getModelVisibility).mockResolvedValue({ version: 3, everyone: true, subjects: [] })
    const { unmount } = render(<ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />)
    expect(await screen.findByRole('switch', { name: 'model:model.everyoneVisible' })).toBeVisible()
    expect(screen.queryByText('model:model.visibilityTenantHelp')).toBeNull()
    unmount()
    render(<locationContext.Provider value={{ appConfig: { multiTenantEnabled: true } } as never}>
        <ModelAccessDialog model={{ id: 7, name: 'Model' }} onClose={vi.fn()} />
    </locationContext.Provider>)
    expect(await screen.findByRole('switch', { name: 'model:model.currentTenantEveryone' })).toBeVisible()
    expect(screen.getByText('model:model.visibilityTenantHelp')).toBeVisible()
})
