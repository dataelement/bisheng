import { useContext, useEffect, useState } from 'react'
import { locationContext } from '@/contexts/locationContext'
import { useTranslation } from 'react-i18next'
import { Alert } from '@bisheng/ui'
import { getAuditScopeApi, type AuditScope } from '@/controllers/API/log'
import { auditScopeDescription } from './auditScopeDescription'

export function AuditScopeNotice() {
  const { t } = useTranslation()
  const { multiTenantEnabled } = useContext(locationContext).appConfig
  const [scope, setScope] = useState<AuditScope | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let active = true
    getAuditScopeApi()
      .then((next) => {
        if (active) setScope(next)
      })
      .catch(() => {
        if (active) setFailed(true)
      })
    return () => {
      active = false
    }
  }, [])

  if (failed) return <Alert className="audit-scope-notice shrink-0" type="warning" description={t('log.scope.loadFailed')} />
  if (!scope) return null
  return <Alert className="audit-scope-notice shrink-0" description={auditScopeDescription(scope, t, multiTenantEnabled)} />
}
