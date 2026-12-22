import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import LabelSelect from './LabelSelect'

const { user, create } = vi.hoisted(() => ({
    user: { role: 'user', is_child_admin: false },
    create: vi.fn(async () => ({ id: 2, name: 'New' })),
}))
vi.mock('@/contexts/userContext', async () => ({
    userContext: (await import('react')).createContext({ user }),
}))
vi.mock('@/controllers/API/label', () => ({ createLabelApi: create }))
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }))
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({ bsConfirm: vi.fn() }))

afterEach(() => {
    cleanup()
    vi.clearAllMocks()
})

it.each([
    ['user', true, true],
    ['admin', false, true],
    ['user', false, false],
] as const)('gates label management for role %s, child admin %s', async (role, childAdmin, allowed) => {
    Object.assign(user, { role, is_child_admin: childAdmin })
    const onUpdate = vi.fn()
    render(
        <LabelSelect labels={[]} all={[{ value: 1, label: 'Existing' }]} resource={{ id: 'app' }} onUpdate={onUpdate}>
            <button>Labels</button>
        </LabelSelect>
    )
    fireEvent.click(screen.getByText('Labels'))
    const row = (await screen.findByText('Existing')).closest('.group')
    expect(Boolean(row?.querySelector('.lucide-square-pen'))).toBe(allowed)
    const input = screen.getByPlaceholderText('chat.searchLabels')
    fireEvent.change(input, { target: { value: 'New' } })
    expect(Boolean(screen.queryByText(/create.*New/))).toBe(allowed)
    fireEvent.keyDown(input, { key: 'Enter' })
    if (allowed) await waitFor(() => expect(onUpdate).toHaveBeenCalledOnce())
    expect(create).toHaveBeenCalledTimes(allowed ? 1 : 0)
})
