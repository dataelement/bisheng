import { Dialog } from '@/components/bs-ui/dialog'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import CodeExecutor from './CodeExecutor'

// Platform super admin only: sandbox endpoints/token live in one deployment-wide
// config row (F086 AC-02), so a tenant admin must never call those endpoints.
let currentUser: Record<string, unknown> = {}

vi.mock('@/contexts/userContext', async () => {
    const { createContext } = await import('react')
    return {
        userContext: createContext({
            get user() {
                return currentUser
            },
            setUser: () => undefined,
        }),
    }
})

const api = vi.hoisted(() => ({
    getSandboxConfApi: vi.fn(),
    saveSandboxConfApi: vi.fn(),
    testSandboxConfApi: vi.fn(),
}))

vi.mock('@/controllers/API/tools', () => ({
    getSandboxConfApi: api.getSandboxConfApi,
    saveSandboxConfApi: api.saveSandboxConfApi,
    testSandboxConfApi: api.testSandboxConfApi,
}))

afterEach(() => {
    cleanup()
    currentUser = {}
    api.getSandboxConfApi.mockReset()
    api.saveSandboxConfApi.mockReset()
    api.testSandboxConfApi.mockReset()
})

function renderWithExecutionMode(mode: string) {
    const onSubmit = vi.fn()
    render(
        <Dialog open>
            <CodeExecutor formData={{ type: mode, config: {} }} onSubmit={onSubmit} />
        </Dialog>,
    )
    return onSubmit
}

it('does not read or write the global sandbox settings for a tenant admin', () => {
    api.getSandboxConfApi.mockResolvedValue({})
    const onSubmit = renderWithExecutionMode('container')

    expect(api.getSandboxConfApi).not.toHaveBeenCalled()
    expect(screen.getByText('sandboxAdminOnlyHint')).toBeInTheDocument()
    expect(screen.queryByLabelText(/sandboxAddressLabel/)).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'save' }))
    expect(api.saveSandboxConfApi).not.toHaveBeenCalled()
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ type: 'container' }))
})

it('validates and saves the same script time limit in every execution mode', () => {
    const onSubmit = renderWithExecutionMode('local')
    const input = screen.getByTestId('code-exec-max-runtime')
    expect(input).toHaveValue(1800)

    fireEvent.change(input, { target: { value: '9' } })
    fireEvent.click(screen.getByRole('button', { name: 'save' }))
    expect(screen.getByText('codeExecutionTimeLimitInvalid')).toBeInTheDocument()
    expect(onSubmit).not.toHaveBeenCalled()

    fireEvent.change(input, { target: { value: '90' } })
    fireEvent.click(screen.getByTestId('code-exec-mode-container'))
    fireEvent.click(screen.getByRole('button', { name: 'save' }))
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({ type: 'container', max_runtime_s: 90 }))
})

it('loads the sandbox fields for the platform super admin', async () => {
    currentUser = { is_global_super: true }
    api.getSandboxConfApi.mockResolvedValue({
        endpoints: ['http://code-runner-1:8080'],
        token: '********',
        address_source: 'page',
        token_source: 'page',
        deployment_address: '',
    })
    renderWithExecutionMode('container')

    await waitFor(() => expect(api.getSandboxConfApi).toHaveBeenCalledOnce())
    expect(await screen.findByLabelText(/sandboxAddressLabel/)).toHaveValue('http://code-runner-1:8080')
})
