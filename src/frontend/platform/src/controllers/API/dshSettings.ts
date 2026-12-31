import request from '@/controllers/request'
import { parseDshLaunchBase } from '@/utils/dshLaunch'
import { notifyDshBrowserConfigChanged, type DshDownloadPolicy } from '@bisheng/api-client'

export type DshManagementSettings = { enabled: boolean; download_url: string | null; launch_url: string }
export type DshBrowserConfig = DshDownloadPolicy & DshManagementSettings & {
    management_enabled: boolean
    credit_billing_enabled?: boolean
}

export function parseDshManagementSettings(raw: unknown): DshManagementSettings {
    if (!raw || typeof raw !== 'object' || !('enabled' in raw) || typeof raw.enabled !== 'boolean'
        || !('download_url' in raw) || (raw.download_url !== null && typeof raw.download_url !== 'string')) {
        throw new Error('Invalid DSH settings response')
    }
    if (raw.download_url !== null) {
        const url = new URL(raw.download_url)
        if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
            throw new Error('Invalid DSH download URL')
        }
    }
    return { enabled: raw.enabled, download_url: raw.download_url, launch_url: parseDshLaunchBase('launch_url' in raw ? raw.launch_url : undefined) }
}

export async function getDshBrowserConfig(signal?: AbortSignal): Promise<DshBrowserConfig> {
    const raw: unknown = await request.get('/api/v1/dsh/browser-config', { signal })
    const settings = parseDshManagementSettings(raw)
    if (!raw || typeof raw !== 'object' || !('management_enabled' in raw) || typeof raw.management_enabled !== 'boolean') {
        throw new Error('Invalid DSH deployment response')
    }
    const creditBillingEnabled = 'credit_billing_enabled' in raw && typeof raw.credit_billing_enabled === 'boolean'
        ? raw.credit_billing_enabled
        : settings.enabled
    return {
        ...settings,
        ...('update_source' in raw && raw.update_source != null ? {
            update_source: raw.update_source === 'official' || raw.update_source === 'local' ? raw.update_source : null,
            update_targets: 'update_targets' in raw && Array.isArray(raw.update_targets) ? raw.update_targets : [],
            download_url: null,
        } : {}),
        management_enabled: raw.management_enabled,
        credit_billing_enabled: creditBillingEnabled,
    }
}

export async function saveDshManagementSettings(value: Omit<DshManagementSettings, "download_url"> & Partial<Pick<DshManagementSettings, "download_url">>): Promise<DshManagementSettings> {
    const result = parseDshManagementSettings(await request.put('/api/v1/dsh/admin/settings', value))
    notifyDshBrowserConfigChanged()
    return result
}
