import { LoadingState } from '@/components/bs-icons/loading/LoadingState'
import { userContext } from '@/contexts/userContext'
import { useDshBrowserConfig } from '@/hooks/useDshBrowserConfig'
import type { DshSection } from '@/pages/DshPage/sections'
import { useContext } from 'react'
import { useTranslation } from 'react-i18next'
import { CreditRulesView } from './CreditRulesView'
import { CreditSettingsPanel } from './CreditSettingsPanel'
import { AuditHistory } from './AuditHistory'
import { UpdatesPanel } from './UpdatesPanel'
import { SettingsPanel } from './SettingsPanel'
import { ModelAuditPanel } from './ModelAuditPanel'

interface DshManagementProps {
    section?: DshSection
}

export function DshManagement({ section = 'credits' }: DshManagementProps) {
    const { t } = useTranslation()
    const { user } = useContext(userContext)
    const { config, failed } = useDshBrowserConfig()
    const canEdit = user?.is_global_super === true
    if (!config) return failed ? <div role="alert">{t('dsh.unavailable')}</div> : <LoadingState size="page" label={t('dsh.loading')} className="h-full" />
    if (!config.management_enabled) return <p>{t('dsh.managementUnavailable')}</p>
    const billingEnabled = config.credit_billing_enabled ?? config.enabled
    const activeSection = !billingEnabled && section === 'credits' ? 'access' : section
    return <div className="flex h-full min-h-0 flex-col px-2 py-4">
        <div className="min-h-0 flex-1 overflow-y-auto">
            {activeSection === 'credits' && <div className="space-y-8">
                <CreditSettingsPanel />
                <CreditRulesView />
            </div>}
            {activeSection === 'model-audit' && <ModelAuditPanel />}
            {activeSection === 'operations' && <AuditHistory revision={0} />}
            {activeSection === 'access' && <>
                <SettingsPanel settings={config} canEdit={canEdit} />
                {canEdit && <UpdatesPanel />}
            </>}
        </div>
    </div>
}
