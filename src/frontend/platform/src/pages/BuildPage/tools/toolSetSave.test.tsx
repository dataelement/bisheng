import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { createRef, type ForwardRefExoticComponent, type RefAttributes } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import ToolSet from './ToolSet'

// ToolSet's props are untyped upstream, so declare just the surface this test drives.
type ToolSetHandle = { edit: (item: unknown) => void }
const TypedToolSet = ToolSet as unknown as ForwardRefExoticComponent<
    { onChange?: (saved?: { id?: number | string; extra?: string }) => void } & RefAttributes<ToolSetHandle>
>

const api = vi.hoisted(() => ({
    updateToolApi: vi.fn(),
}))

vi.mock('@/controllers/API/tools', () => ({
    updateToolApi: api.updateToolApi,
    getSandboxConfApi: vi.fn().mockResolvedValue({}),
    saveSandboxConfApi: vi.fn(),
    testSandboxConfApi: vi.fn(),
}))

vi.mock('@/contexts/userContext', async () => {
    const { createContext } = await import('react')
    // Tenant admin: has `edit` on the builtin tool but is not the global super
    // admin, so the dialog must still save the execution mode.
    return { userContext: createContext({ user: { is_global_super: false }, setUser: () => undefined }) }
})

afterEach(() => {
    cleanup()
    api.updateToolApi.mockReset()
})

it('saves the execution mode picked in the code-executor dialog', async () => {
    api.updateToolApi.mockResolvedValue({ extra: '{"type":"container","config":{"container":{}}}' })
    const ref = createRef<ToolSetHandle>()
    const onChange = vi.fn()
    render(<TypedToolSet ref={ref} onChange={onChange} />)

    ref.current!.edit({
        id: 24,
        // ToolSet dispatches the code-executor form by this persisted preset
        // name; it is backend data, not UI copy.
        // eslint-disable-next-line no-restricted-syntax
        name: '代码执行器',
        extra: '{"type":"local","config":{"container":{}}}',
        children: [{ tool_key: 'bisheng_code_interpreter' }],
    })

    fireEvent.click(await screen.findByRole('radio', { name: /executionContainerLabel/ }))
    expect(screen.getByRole('radio', { name: /executionContainerLabel/ })).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'save' }))

    await waitFor(() => expect(api.updateToolApi).toHaveBeenCalledTimes(1))
    expect(api.updateToolApi).toHaveBeenCalledWith(24, expect.objectContaining({ type: 'container' }))
    // The parent refreshes its cached row from this echo instead of waiting for
    // the slow list request, so reopening the dialog shows the saved mode.
    await waitFor(() => expect(onChange).toHaveBeenCalledWith({
        id: 24,
        extra: '{"type":"container","config":{"container":{}}}',
    }))
})
