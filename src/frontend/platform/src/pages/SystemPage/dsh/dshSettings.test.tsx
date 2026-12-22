import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DSH_BROWSER_CONFIG_QUERY_KEY, notifyDshBrowserConfigChanged, subscribeDshBrowserConfigChanges } from '@bisheng/api-client'
import { fireEvent, render, screen, waitFor, act } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { getDshBrowserConfig, saveDshManagementSettings } from '@/controllers/API/dshSettings'
import { toast } from '@bisheng/ui'
import { SettingsPanel } from './SettingsPanel'
import { DshManagement } from './index'

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, values?: Record<string, unknown>) => key === 'dsh.seatSummary' ? `Seats ${values?.assigned} / ${values?.limit}` : key }) }))
vi.mock('@/controllers/API/dshSettings', () => ({ getDshBrowserConfig: vi.fn(), saveDshManagementSettings: vi.fn() }))
const actor = vi.hoisted(() => ({ role: 'admin', is_global_super: true }))
vi.mock('@/contexts/userContext', async () => ({ userContext: (await import('react')).createContext({ user: actor }) }))
vi.mock('./CreditRulesView', () => ({ CreditRulesView: () => <p>credit-content</p> }))
vi.mock('./CreditSettingsPanel', () => ({ CreditSettingsPanel: () => <p>credit-settings</p> }))
vi.mock('./UpdatesPanel', () => ({ UpdatesPanel: () => <p>updates-panel</p> }))
vi.mock('./OperationStatus', () => ({ OperationStatus: () => null }))

let queryClient: QueryClient
let stop: () => void
function renderManagement(section?: React.ComponentProps<typeof DshManagement>['section']) {
    return render(<QueryClientProvider client={queryClient}><DshManagement section={section} /></QueryClientProvider>)
}
afterEach(() => { stop(); queryClient.clear() })
beforeEach(() => {
    queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } } })
    stop = subscribeDshBrowserConfigChanges(() => { void queryClient.invalidateQueries({ queryKey: DSH_BROWSER_CONFIG_QUERY_KEY }) })
    actor.is_global_super = true
    vi.resetAllMocks()
    vi.spyOn(toast, 'show').mockImplementation(() => '')
    vi.mocked(getDshBrowserConfig).mockResolvedValue({ management_enabled: true, enabled: false, download_url: null, launch_url: 'dsh-desktop://login' })
})

describe('DSH deployment and business settings', () => {
    it('opens credit settings by default and keeps access settings in their own section', async () => {
        vi.mocked(getDshBrowserConfig).mockResolvedValue({ management_enabled: true, enabled: true, download_url: null, launch_url: 'dsh-desktop://login' })
        const { rerender } = renderManagement()
        expect(await screen.findByText('credit-content')).toBeInTheDocument()
        expect(screen.queryByText('updates-panel')).toBeNull()
        expect(screen.queryByRole('textbox', { name: /dsh.launchAddress/ })).toBeNull()
        rerender(<QueryClientProvider client={queryClient}><DshManagement section="access" /></QueryClientProvider>)
        expect(screen.getByRole('textbox', { name: /dsh.launchAddress/ })).toBeInTheDocument()
        expect(screen.getByText('updates-panel')).toBeInTheDocument()
        expect(screen.queryByText('credit-content')).toBeNull()
    })
    it('hides update administration for a user without global administrator rights', async () => {
        actor.is_global_super = false
        renderManagement('access')
        await screen.findByRole('textbox', { name: /dsh.launchAddress/ })
        expect(screen.queryByText('updates-panel')).toBeNull()
        expect(screen.queryByRole('button', { name: 'dsh.editSettings' })).toBeNull()
    })
    it('keeps settings accessible while business is disabled and avoids license/seat calls', async () => {
        renderManagement()
        await screen.findByRole('textbox', { name: /dsh.launchAddress/ })
        expect(screen.queryByRole('switch')).toBeNull()
        expect(screen.queryByText('credit-content')).toBeNull()
    })
    it('does not render management when deployment is disabled', async () => {
        vi.mocked(getDshBrowserConfig).mockResolvedValue({ management_enabled: false, enabled: false, download_url: null, launch_url: 'dsh-desktop://login' })
        renderManagement()
        await waitFor(() => expect(screen.queryByText('dsh.loading')).toBeNull())
        expect(screen.queryByText('dsh.accessSettings')).toBeNull()
        expect(screen.queryByText('updates-panel')).toBeNull()
    })
    it('saves the typed fields and never submits License settings', async () => {
        vi.mocked(saveDshManagementSettings).mockResolvedValue({ enabled: true, download_url: 'http://downloads.test/dsh', launch_url: 'dsh-desktop-test://login' })
        render(<SettingsPanel settings={{ enabled: false, download_url: null, launch_url: 'dsh-desktop://login' }} canEdit />)
        expect(screen.queryByRole('textbox', { name: /dsh.downloadAddress/ })).toBeNull()
        expect(screen.getByRole('textbox', { name: /dsh.launchAddress/ })).toBeDisabled()
        fireEvent.click(screen.getByRole('button', { name: 'dsh.editSettings' }))
        expect(saveDshManagementSettings).not.toHaveBeenCalled()
        fireEvent.change(screen.getByRole('textbox', { name: /dsh.launchAddress/ }), { target: { value: 'dsh-desktop-test://login' } })
        fireEvent.click(screen.getByText('dsh.saveSettings'))
        await waitFor(() => expect(toast.show).toHaveBeenCalledWith({ type: 'success', message: 'dsh.settingsSaved' }))
        expect(screen.queryByText('dsh.settingsSaved')).toBeNull()
        expect(screen.getByRole('button', { name: 'dsh.editSettings' })).toBeEnabled()
        expect(saveDshManagementSettings).toHaveBeenCalledWith({ enabled: true, launch_url: 'dsh-desktop-test://login' })
    })
    it('retains the draft and shows a failure without claiming success', async () => {
        vi.mocked(saveDshManagementSettings).mockRejectedValue(new Error('Invalid URL'))
        render(<SettingsPanel settings={{ enabled: false, download_url: null, launch_url: 'dsh-desktop://login' }} canEdit />)
        expect(screen.getByRole('textbox', { name: /dsh.launchAddress/ })).toBeDisabled()
        fireEvent.click(screen.getByRole('button', { name: 'dsh.editSettings' }))
        expect(saveDshManagementSettings).not.toHaveBeenCalled()
        fireEvent.change(screen.getByRole('textbox', { name: /dsh.launchAddress/ }), { target: { value: 'invalid' } })
        fireEvent.click(screen.getByText('dsh.saveSettings'))
        await screen.findByRole('alert')
        expect(screen.getByRole('textbox', { name: /dsh.launchAddress/ })).toHaveValue('invalid')
        expect(screen.queryByText('dsh.settingsSaved')).toBeNull()
    })
    it('prevents tenant administrators from editing global settings', () => {
        render(<SettingsPanel settings={{ enabled: false, download_url: null, launch_url: 'dsh-desktop://login' }} canEdit={false} />)
        expect(screen.queryByRole('switch')).toBeNull()
        expect(screen.queryByText('dsh.saveSettings')).toBeNull()
    })
    it('removes active management content on a fresh disabled response', async () => {
        vi.mocked(getDshBrowserConfig).mockResolvedValueOnce({ management_enabled: true, enabled: true, download_url: null, launch_url: 'dsh-desktop://login' })
        renderManagement()
        await screen.findByText('credit-content')
        await act(async () => { notifyDshBrowserConfigChanged() })
        await waitFor(() => expect(screen.queryByText('credit-content')).toBeNull())
        expect(screen.getByRole('textbox', { name: /dsh.launchAddress/ })).toBeTruthy()
    })
})
