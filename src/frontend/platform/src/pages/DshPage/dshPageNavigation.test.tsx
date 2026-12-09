import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { userContext } from '@/contexts/userContext'
import { getDshSafetyCapabilities, getDshSensitivePolicy, saveDshSensitivePolicy } from '@/controllers/API/dshContentSafety'
import DshPage from '.'
import { resolveDshSection } from './sections'

const browserConfig = vi.hoisted(() => ({
    enabled: true, managementEnabled: true, isPro: true as boolean | undefined,
}))

const management = vi.hoisted(() => ({
    scope: { scope_tenant_id: 2 as number | null }, loading: false, refresh: vi.fn(),
}))
vi.mock('@/hooks/useAdminScope', () => ({ useAdminScope: () => management }))

vi.mock('@/contexts/locationContext', async () => {
    const { createContext } = await import('react')
    return { locationContext: createContext({ appConfig: browserConfig }) }
})

vi.mock('@/controllers/API/dshContentSafety', async importOriginal => ({
    ...await importOriginal<typeof import('@/controllers/API/dshContentSafety')>(),
    getDshSafetyCapabilities: vi.fn(),
    getDshSensitivePolicy: vi.fn(),
    saveDshSensitivePolicy: vi.fn(),
}))

vi.mock('@/hooks/useDshBrowserConfig', () => ({
    useDshBrowserConfig: () => ({
        config: {
            management_enabled: browserConfig.managementEnabled,
            enabled: browserConfig.enabled,
            download_url: null,
            launch_url: 'dsh-desktop://login',
        },
        failed: false,
    }),
}))

vi.mock('@/pages/SystemPage/dsh', () => ({
    DshManagement: ({ section }: { section: string }) => (
        <div data-testid="dsh-section">{section}</div>
    ),
}))

vi.mock('./usage-analysis/UsageAnalysisLive', () => ({
    UsageAnalysisLive: ({ tenantId }: { tenantId: number }) => <div data-testid="usage-analysis">{tenantId}</div>,
}))

function LocationProbe() {
    const location = useLocation()
    return <div data-testid="location">{location.pathname}{location.search}</div>
}

describe('DshPage navigation', () => {
    beforeEach(() => {
        vi.clearAllMocks()
        management.scope.scope_tenant_id = 2
        management.loading = false
        browserConfig.isPro = true
        vi.mocked(getDshSafetyCapabilities).mockRejectedValue(new Error('Test gateway unavailable'))
        browserConfig.enabled = true
        browserConfig.managementEnabled = true
    })
    it('renders the sections in the content area and keeps selection in the URL', async () => {
        const user = {
            user_id: 1,
            user_name: 'admin',
            role: 'admin',
            tenant_id: 1,
        }
        const contextValue = {
            user,
            setUser: vi.fn(),
            savedComponents: [],
            addSavedComponent: vi.fn(),
            checkComponentsName: vi.fn(),
            delComponent: vi.fn(),
        }

        render(
            <MemoryRouter initialEntries={['/dsh?tab=usage']}>
                <userContext.Provider value={contextValue}>
                    <DshPage />
                    <LocationProbe />
                </userContext.Provider>
            </MemoryRouter>,
        )

        const tablist = screen.getByRole('tablist', { name: 'dsh.title' })
        expect(tablist.closest('.px-2')).toBeTruthy()
        const tabs = screen.getAllByRole('tab')
        const labels = [
            'dsh.unified.credits', 'dsh.unified.usageAnalysis',
            'dsh.auditTab', 'dsh.contentSafety.title', 'dsh.accessSettings',
            'dsh.problemLogs',
        ]
        expect(tabs).toHaveLength(labels.length)
        labels.forEach((label, index) => expect(tabs[index]).toHaveAccessibleName(label))
        expect(screen.queryByRole('tab', { name: 'dsh.operations' })).toBeNull()
        expect(screen.getByRole('tab', { name: 'dsh.unified.usageAnalysis' })).toHaveAttribute(
            'data-state',
            'active',
        )

        expect(await screen.findByTestId('usage-analysis')).toHaveTextContent('1')
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.unified.credits' }), {
            button: 0,
            ctrlKey: false,
        })
        expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=credits')
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')

        expect(screen.queryByRole('tab', { name: 'dsh.modelAudit' })).toBeNull()
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.auditTab' }), {
            button: 0,
            ctrlKey: false,
        })
        expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=model-audit')
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('model-audit')

        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.contentSafety.title' }), {
            button: 0,
            ctrlKey: false,
        })
        expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=content-safety')
        expect(screen.getByRole('heading', { name: 'dsh.contentSafety.title' })).toBeInTheDocument()

        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.accessSettings' }), {
            button: 0,
            ctrlKey: false,
        })

        expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=access')
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('access')
        expect(screen.queryByRole('tab', { name: 'dsh.enterprisePlugins' })).toBeNull()
    })

    it('redirects the retired enterprise plugins tab to the build page', () => {
        // The page is rendered outside a <Route>, so after the redirect it re-renders at the new
        // location; only the location itself proves the redirect happened.
        renderPage('/dsh?tab=plugins')
        expect(screen.getByTestId('location')).toHaveTextContent('/build/plugins')
    })

    it('opens the problem log download form', () => {
        renderPage('/dsh?tab=problem-logs')
        expect(screen.getByRole('tab', { name: 'dsh.problemLogs' })).toHaveAttribute('data-state', 'active')
        expect(screen.getByRole('textbox', { name: 'dsh.problemLogId' })).toBeInTheDocument()
        expect(screen.getByRole('button', { name: 'dsh.problemLogDownload' })).toBeInTheDocument()
        expect(screen.queryByTestId('dsh-section')).toBeNull()
    })

    it('opens the available default section for a saved audit URL', () => {
        const contextValue = {
            user: { user_id: 1, user_name: 'admin', role: 'admin' },
            setUser: vi.fn(), savedComponents: [], addSavedComponent: vi.fn(),
            checkComponentsName: vi.fn(), delComponent: vi.fn(),
        }
        render(
            <MemoryRouter initialEntries={['/dsh?tab=operations']}>
                <userContext.Provider value={contextValue}>
                    <DshPage />
                </userContext.Provider>
            </MemoryRouter>,
        )
        expect(screen.queryByRole('tab', { name: 'dsh.operations' })).toBeNull()
        expect(screen.getByRole('tab', { name: 'dsh.unified.credits' })).toHaveAttribute('data-state', 'active')
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')
        expect(resolveDshSection('?tab=operations')).toBe('credits')
        expect(resolveDshSection('?tab=operations', ['access'])).toBe('access')
    })

    it.each(['', '?tab=unknown', '?tab=operations', '?tab=models'])('defaults to credits for %s', search => {
        renderPage(`/dsh${search}`)
        expect(screen.getByRole('tab', { name: 'dsh.unified.credits' })).toHaveAttribute('data-state', 'active')
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')
        expect(resolveDshSection(search)).toBe('credits')
        expect(resolveDshSection(search, [])).toBe('credits')
    })

    it.each(['credits'])('hides billing tab when credit billing is disabled and falls back to usage analysis: %s', section => {
        browserConfig.enabled = false
        renderPage(`/dsh?tab=${section}`)
        expect(screen.getAllByRole('tab')).toHaveLength(5)
        expect(screen.queryByRole('tab', { name: 'dsh.unified.credits' })).toBeNull()
        expect(screen.queryByRole('tab', { name: 'dsh.unified.usage' })).toBeNull()
        expect(screen.getByRole('tab', { name: 'dsh.unified.usageAnalysis' })).toHaveAttribute('data-state', 'active')
        expect(screen.getByRole('tab', { name: 'dsh.accessSettings' })).toBeInTheDocument()
    })

    it('redirects ordinary users without exposing management tabs', () => {
        renderPage('/dsh?tab=content-safety', { user_id: 2, user_name: 'user', role: 'user' })
        expect(screen.getByTestId('location')).toHaveTextContent('/403')
        expect(screen.queryByRole('tab')).toBeNull()
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title' })).toBeNull()
    })

    it.each([
        { user_id: 3, user_name: 'global', role: 'user', is_global_super: true },
        { user_id: 4, user_name: 'child', role: 'user', is_child_admin: true },
    ])('preserves management access for $user_name administrators', user => {
        renderPage('/dsh', user)
        expect(screen.getAllByRole('tab')).toHaveLength(user.is_child_admin ? 5 : 6)
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')
        expect(screen.getByRole('tab', { name: 'dsh.contentSafety.title' })).toBeInTheDocument()
    })

    it.each([false, undefined])('hides sensitive controls and skips Gateway calls when isPro=%s', isPro => {
        browserConfig.isPro = isPro
        renderPage('/dsh', { user_id: 1, user_name: 'admin', role: 'admin', tenant_id: 1 })
        expect(screen.queryByRole('tab', { name: 'dsh.contentSafety.title' })).toBeNull()
        expect(screen.getAllByRole('tab')).toHaveLength(5)
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title', hidden: true })).toBeNull()
        expect(getDshSafetyCapabilities).not.toHaveBeenCalled()
        expect(getDshSensitivePolicy).not.toHaveBeenCalled()
        expect(saveDshSensitivePolicy).not.toHaveBeenCalled()
    })

    it.each([
        { user_id: 1, user_name: 'admin', role: 'admin', tenant_id: 1 },
        { user_id: 3, user_name: 'global', role: 'user', is_global_super: true },
        { user_id: 4, user_name: 'child', role: 'user', is_child_admin: true, tenant_id: 1 },
    ])('replaces a non-commercial direct safety URL for $user_name', async user => {
        browserConfig.isPro = false
        renderPage('/dsh?tab=content-safety', user)
        await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=credits'))
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')
        expect(screen.queryByRole('tab', { name: 'dsh.contentSafety.title' })).toBeNull()
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title', hidden: true })).toBeNull()
        expect(getDshSafetyCapabilities).not.toHaveBeenCalled()
        expect(getDshSensitivePolicy).not.toHaveBeenCalled()
        expect(saveDshSensitivePolicy).not.toHaveBeenCalled()
    })

    it('defers a direct safety URL until the commercial flag is loaded', async () => {
        browserConfig.isPro = undefined
        const view = renderPage('/dsh?tab=content-safety', {
            user_id: 1, user_name: 'admin', role: 'admin', tenant_id: 1,
        })
        expect(screen.getByTestId('dsh-section')).toHaveTextContent('credits')
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title', hidden: true })).toBeNull()
        expect(getDshSafetyCapabilities).not.toHaveBeenCalled()
        expect(screen.getByTestId('location')).toHaveTextContent('/dsh?tab=content-safety')
        browserConfig.isPro = true
        view.rerenderPage()
        expect(screen.getByRole('tab', { name: 'dsh.contentSafety.title' })).toHaveAttribute('data-state', 'active')
        expect(screen.getByRole('heading', { name: 'dsh.contentSafety.title' })).toBeInTheDocument()
        await waitFor(() => expect(getDshSafetyCapabilities).toHaveBeenCalledTimes(1))
    })

    it('unmounts visited safety controls if the edition becomes non-commercial', async () => {
        const view = renderPage('/dsh?tab=content-safety', {
            user_id: 1, user_name: 'admin', role: 'admin', tenant_id: 1,
        })
        await waitFor(() => expect(getDshSafetyCapabilities).toHaveBeenCalledTimes(1))
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.unified.usageAnalysis' }), { button: 0, ctrlKey: false })
        browserConfig.isPro = false
        view.rerenderPage()
        expect(await screen.findByTestId('usage-analysis')).toHaveTextContent('1')
        expect(screen.queryByRole('tab', { name: 'dsh.contentSafety.title' })).toBeNull()
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title', hidden: true })).toBeNull()
        expect(getDshSafetyCapabilities).toHaveBeenCalledTimes(1)
        expect(getDshSensitivePolicy).not.toHaveBeenCalled()
        expect(saveDshSensitivePolicy).not.toHaveBeenCalled()
    })

    it('keeps analytics out of a department administrator’s tabs and direct URLs', async () => {
        renderPage('/dsh?tab=usage', {
            user_id: 3, user_name: 'department-admin', role: 'user', tenant_id: 2, is_child_admin: true,
        })
        await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/403'))
        expect(screen.queryByTestId('usage-analysis')).not.toBeInTheDocument()
        expect(screen.queryByRole('tab', { name: 'dsh.unified.usageAnalysis' })).not.toBeInTheDocument()
    })

    it('reads and saves safety settings for the top-level management tenant', async () => {
        const policy = safetyPolicy('Child words')
        vi.mocked(getDshSafetyCapabilities).mockResolvedValue({
            available: true, enabled: true, configuration_ready: true,
            builtin_digest: policy.builtin_digest, limits: policy.limits,
        })
        vi.mocked(getDshSensitivePolicy).mockResolvedValue(policy)
        vi.mocked(saveDshSensitivePolicy).mockResolvedValue({ ...policy, version: 2, effective_within_seconds: 5 })
        renderPage('/dsh?tab=content-safety', {
            user_id: 1, user_name: 'global', role: 'admin', is_global_super: true, tenant_id: 1,
        })
        const words = await screen.findByRole('textbox', { name: 'dsh.contentSafety.settings.custom_words' })
        expect(words).toHaveValue('Child words')
        expect(getDshSafetyCapabilities).toHaveBeenCalledWith(2, expect.any(AbortSignal))
        expect(getDshSensitivePolicy).toHaveBeenCalledWith(2, expect.any(AbortSignal))
        expect(screen.queryByRole('combobox', { name: 'dsh.modelAuditView.selectTenant' })).toBeNull()
        fireEvent.change(words, { target: { value: 'Updated child words' } })
        fireEvent.click(screen.getByRole('button', { name: 'dsh.contentSafety.actions.save' }))
        await waitFor(() => expect(saveDshSensitivePolicy).toHaveBeenCalledWith(
            2, expect.objectContaining({ custom_words: 'Updated child words' }),
        ))
    })

    it('does not send safety requests without a confirmed management tenant', () => {
        management.scope.scope_tenant_id = null
        renderPage('/dsh?tab=content-safety', {
            user_id: 1, user_name: 'global', role: 'admin', is_global_super: true, tenant_id: 1,
        })
        expect(getDshSafetyCapabilities).not.toHaveBeenCalled()
        expect(getDshSensitivePolicy).not.toHaveBeenCalled()
        expect(saveDshSensitivePolicy).not.toHaveBeenCalled()
        expect(screen.queryByRole('textbox')).toBeNull()
    })

    it('discards safety drafts when the management tenant changes', async () => {
        const policy = safetyPolicy('First tenant words')
        vi.mocked(getDshSafetyCapabilities).mockResolvedValue({
            available: true, enabled: true, configuration_ready: true,
            builtin_digest: policy.builtin_digest, limits: policy.limits,
        })
        vi.mocked(getDshSensitivePolicy).mockResolvedValueOnce(policy)
            .mockResolvedValueOnce(safetyPolicy('Next tenant words'))
        const view = renderPage('/dsh?tab=content-safety', {
            user_id: 1, user_name: 'global', role: 'admin', is_global_super: true, tenant_id: 1,
        })
        const words = await screen.findByRole('textbox', { name: 'dsh.contentSafety.settings.custom_words' })
        fireEvent.change(words, { target: { value: 'Unsaved old draft' } })
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.unified.usageAnalysis' }), { button: 0, ctrlKey: false })
        management.scope.scope_tenant_id = 3
        view.rerenderPage()
        fireEvent.mouseDown(screen.getByRole('tab', { name: 'dsh.contentSafety.title' }), { button: 0, ctrlKey: false })
        await waitFor(() => expect(screen.getByRole('textbox', { name: 'dsh.contentSafety.settings.custom_words' })).toHaveValue('Next tenant words'))
        expect(getDshSensitivePolicy).toHaveBeenLastCalledWith(3, expect.any(AbortSignal))
        expect(screen.queryByDisplayValue('Unsaved old draft')).toBeNull()
        expect(saveDshSensitivePolicy).not.toHaveBeenCalled()
    })

    it("uses a tenant administrator's real home rather than the super-admin selection", async () => {
        renderPage('/dsh?tab=content-safety', {
            user_id: 4, user_name: 'child', role: 'user', is_child_admin: true, tenant_id: 1, leaf_tenant_id: 7,
        })
        await waitFor(() => expect(getDshSafetyCapabilities).toHaveBeenCalledWith(7, expect.any(AbortSignal)))
    })

    it('keeps navigation hidden when management is unavailable', () => {
        browserConfig.managementEnabled = false
        renderPage('/dsh?tab=content-safety')
        expect(screen.queryByRole('tab')).toBeNull()
        expect(screen.getByText('dsh.managementUnavailable')).toBeInTheDocument()
        expect(screen.queryByRole('heading', { name: 'dsh.contentSafety.title' })).toBeNull()
    })
})

function renderPage(
    initialEntry: string,
    user: { user_id: number; user_name: string; role: string; is_global_super?: boolean; is_child_admin?: boolean; tenant_id?: number; leaf_tenant_id?: number } = {
        user_id: 1, user_name: 'admin', role: 'admin', tenant_id: 1,
    },
) {
    const contextValue = {
        user,
        setUser: vi.fn(), savedComponents: [], addSavedComponent: vi.fn(),
        checkComponentsName: vi.fn(), delComponent: vi.fn(),
    }
    const content = () => (
        <MemoryRouter initialEntries={[initialEntry]}>
            <userContext.Provider value={contextValue}>
                <DshPage />
                <LocationProbe />
            </userContext.Provider>
        </MemoryRouter>
    )
    const view = render(content())
    return { ...view, rerenderPage: () => view.rerender(content()) }
}

function safetyPolicy(words: string) {
    return {
        version: 1, enabled: true, input_enabled: true, output_enabled: false,
        words_types: ['2'] as ('1' | '2')[], custom_words: words, auto_reply: 'Blocked',
        builtin_digest: 'a'.repeat(64), effective_word_count: 1,
        limits: {
            custom_words_max_bytes: 1048576, effective_words_max_count: 30000,
            effective_words_max_bytes: 1048576, word_max_codepoints: 256,
            request_max_bytes: 33554432, response_max_bytes: 33554432,
            event_max_bytes: 8388608, rule_refs_max_count: 20,
        },
    }
}
