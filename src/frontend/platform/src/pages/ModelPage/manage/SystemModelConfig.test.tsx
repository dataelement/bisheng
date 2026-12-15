import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SystemModelConfig from './SystemModelConfig'

const { readScope, getTenants, appConfig } = vi.hoisted(() => ({
    readScope: vi.fn(() => ({ scope: { scope_tenant_id: null } })),
    appConfig: { isPro: false },
    getTenants: vi.fn().mockResolvedValue({ data: [] }),
}))
vi.mock('@/contexts/userContext', async () => {
    const { createContext } = await import('react')
    return { userContext: createContext({ user: { is_child_admin: true } }) }
})
vi.mock('@/contexts/locationContext', async () => {
    const { createContext } = await import('react')
    return { locationContext: createContext({ appConfig }) }
})
vi.mock('./tabs/PrivacyRedaction', () => ({ PrivacyRedaction: () => <div>privacy settings</div> }))
vi.mock('@/hooks/useAdminScope', () => ({ useAdminScope: readScope }))
vi.mock('@/controllers/API/tenant', () => ({ getTenantsApi: getTenants }))
vi.mock('./tabs/WorkbenchModel', () => ({ default: () => <div>workbench settings</div> }))
vi.mock('./tabs/KnowledgeModel', () => ({ KnowledgeModel: () => <div>knowledge settings</div> }))
vi.mock('./tabs/AssisModel', () => ({ default: () => <div>assistant settings</div> }))
vi.mock('./tabs/EvaluationModel', () => ({ default: () => <div>evaluation settings</div> }))
vi.mock('./tabs/WorkflowModel', () => ({ default: () => <div>workflow settings</div> }))
vi.mock('./SystemModelDiagnostics', () => ({ SystemModelDiagnostics: () => null }))
afterEach(() => { cleanup(); vi.clearAllMocks(); appConfig.isPro = false })

describe('system model settings navigation', () => {
    it('shows privacy settings only in the commercial edition', () => {
        const { rerender } = render(<SystemModelConfig data={[]} defaultTab="privacy" onBack={vi.fn()} />)
        expect(screen.queryByRole('tab', { name: 'privacy.title' })).not.toBeInTheDocument()
        appConfig.isPro = true
        rerender(<SystemModelConfig data={[]} defaultTab="privacy" onBack={vi.fn()} />)
        expect(screen.getByRole('tab', { name: 'privacy.title' })).toBeVisible()
        expect(screen.getByText('privacy settings')).toBeVisible()
    })
    it('keeps the requested tab and notifies the page when switching panels', () => {
        const onTabChange = vi.fn()
        render(<SystemModelConfig data={[]} defaultTab="knowledge" onBack={vi.fn()} onTabChange={onTabChange} />)
        expect(screen.getByText('knowledge settings')).toBeVisible()
        expect(screen.queryByRole('tab', { name: 'model.assistantModel' })).not.toBeInTheDocument()
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'model.workflowModel' }), { button: 0, ctrlKey: false })
        expect(onTabChange).toHaveBeenCalledWith('workflow')
        expect(screen.getByText('workflow settings')).toBeVisible()
        expect(screen.queryByText('knowledge settings')).not.toBeInTheDocument()
    })
    it('opens the workbench settings for the retired assistant tab URL', () => {
        render(<SystemModelConfig data={[]} defaultTab="assis" onBack={vi.fn()} />)
        expect(screen.getByText('workbench settings')).toBeVisible()
        expect(screen.queryByText('assistant settings')).not.toBeInTheDocument()
    })
    it('does not issue super-admin requests for a child admin and keeps the back action', () => {
        const onBack = vi.fn()
        render(<SystemModelConfig data={[]} onBack={onBack} />)
        expect(readScope).toHaveBeenCalledWith({ enabled: false })
        expect(getTenants).not.toHaveBeenCalled()
        fireEvent.click(screen.getByRole('button', { name: 'back' }))
        expect(onBack).toHaveBeenCalledOnce()
    })
})
