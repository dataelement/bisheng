import { Dialog } from '@/components/bs-ui/dialog'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { createContext } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import CodeExecutor from './CodeExecutor'

vi.mock('@/contexts/userContext', () => ({
    userContext: createContext({ user: { is_global_super: true }, setUser: () => undefined }),
}))

vi.mock('@/controllers/API/tools', () => ({
    getSandboxConfApi: vi.fn().mockResolvedValue({}),
    saveSandboxConfApi: vi.fn(),
    testSandboxConfApi: vi.fn(),
}))

afterEach(cleanup)

function renderForm() {
    render(
        <Dialog open>
            <CodeExecutor formData={{ type: 'local', config: {} }} onSubmit={vi.fn()} />
        </Dialog>,
    )
}

it('selects the sandbox mode when its circle is clicked', () => {
    renderForm()
    fireEvent.click(screen.getByRole('radio', { name: /executionContainerLabel/ }))
    expect(screen.getByRole('radio', { name: /executionContainerLabel/ })).toHaveAttribute('aria-checked', 'true')
})

it('selects the sandbox mode when its text label is clicked', () => {
    renderForm()
    fireEvent.click(screen.getByText('executionContainerLabel'))
    expect(screen.getByRole('radio', { name: /executionContainerLabel/ })).toHaveAttribute('aria-checked', 'true')
})
