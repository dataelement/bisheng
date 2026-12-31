import { LoadingState } from '@/components/bs-icons/loading/LoadingState'
import { userContext } from '@/contexts/userContext'
import { useDshBrowserConfig } from '@/hooks/useDshBrowserConfig'
import type { DshSection } from '@/pages/DshPage/sections'
import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { AuditHistory } from './AuditHistory'
import { UpdatesPanel } from './UpdatesPanel'
import { SettingsPanel } from './SettingsPanel'
import { ModelAuditPanel } from './ModelAuditPanel'

interface DshManagementProps {
    section?: DshSection
}

export function DshManagement({ section = 'access' }: DshManagementProps) {
    const { t } = useTranslation()
    const { user } = useContext(userContext)
    const { config, failed } = useDshBrowserConfig()
    const canEdit = user?.is_global_super === true
    if (!config) return failed ? <div role="alert">{t('dsh.unavailable')}</div> : <LoadingState size="page" label={t('dsh.loading')} className="h-full" />
    if (!config.management_enabled) return <p>{t('dsh.managementUnavailable')}</p>
    return <div className="flex h-full min-h-0 flex-col px-2 py-4">
        <div className="min-h-0 flex-1 overflow-y-auto">
            {section === 'model-audit' && <ModelAuditPanel />}
            {section === 'operations' && <AuditHistory revision={0} />}
            {section === 'access' && <>
                <SettingsPanel settings={config} canEdit={canEdit} />
                {canEdit && <UpdatesPanel />}
            </>}
        </div>
    </div>
}
