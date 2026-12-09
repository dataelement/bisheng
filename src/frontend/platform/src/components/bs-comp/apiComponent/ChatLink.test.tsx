import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { GuestLinkSettings } from '@/controllers/API/guestLink'
import NoLoginLink from './ChatLink'

const mock = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }))
vi.mock('@/controllers/API/guestLink', () => ({ getGuestLinkApi: mock.get, patchGuestLinkApi: mock.patch }))
vi.mock('react-syntax-highlighter', () => ({ Prism: ({ children }: { children: string }) => <pre>{children}</pre> }))

let settings: GuestLinkSettings
afterEach(cleanup)
beforeEach(() => {
    vi.clearAllMocks()
    settings = {
        enabled: true, follow_system_default: true, user_id: null,
        operator_user_id: 1, operator_user_name: 'root-super',
        default_operator_user_id: 1, default_operator_user_name: 'root-super', default_operator_in_tenant: false,
        system_guest_access: true, can_edit: true,
        warnings: { operator_is_admin: true, default_not_in_tenant: true, operator_inactive: true },
        candidates: [{ user_id: 8, user_name: 'child-member' }],
    }
    mock.get.mockImplementation(() => Promise.resolve(settings))
    mock.patch.mockImplementation(() => Promise.resolve({ ...settings, follow_system_default: false, user_id: 8,
        operator_user_id: 8, operator_user_name: 'child-member',
        warnings: { operator_is_admin: false, default_not_in_tenant: false, operator_inactive: false } }))
})

function setup() {
    render(<MemoryRouter initialEntries={['/assistant/app']}><Routes>
        <Route path="/assistant/:id" element={<NoLoginLink type="assistant" noLogin />} />
    </Routes></MemoryRouter>)
}

it('shows a prompt instead of a cross-tenant default ID and lets the user choose a local person', async () => {
    setup()
    const select = await screen.findByPlaceholderText('api.guestSelectOperator')
    expect(screen.queryByText('root-super')).not.toBeInTheDocument()
    fireEvent.click(select)
    fireEvent.click(await screen.findByRole('option', { name: 'child-member' }))
    await waitFor(() => expect(mock.patch).toHaveBeenCalledWith('assistant', 'app', { user_id: 8 }))
})

it('disables restoration when the system default does not belong to the application tenant', async () => {
    settings.follow_system_default = false
    settings.user_id = settings.operator_user_id = 8
    settings.operator_user_name = 'child-member'
    settings.warnings = { operator_is_admin: false, default_not_in_tenant: false, operator_inactive: false }
    setup()
    const restore = await screen.findByRole('button', { name: 'api.restoreSystemDefault' })
    expect(restore).toBeDisabled()
    fireEvent.click(restore)
    expect(mock.patch).not.toHaveBeenCalled()
})

it('preserves a valid same-tenant default label', async () => {
    settings.default_operator_in_tenant = true
    settings.warnings = { operator_is_admin: true, default_not_in_tenant: false, operator_inactive: false }
    settings.candidates.push({ user_id: 1, user_name: 'root-super' })
    setup()
    await screen.findByRole('combobox', { name: 'api.guestOperator' })
    expect(screen.getByText('root-super · api.systemDefault')).toBeVisible()
})
