import { Switch } from '@bisheng/ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { saveModelVision } from '@/controllers/API/systemModelSettings'
import type { ModelVisionRow } from '@/controllers/API/modelPricing'
import { showApiError } from '@/controllers/request'
import { ModelFieldHint } from '../ModelFieldHint'

interface ModelVisionSwitchProps {
    modelId: number
    row?: ModelVisionRow
    onSaved: () => Promise<unknown>
}

export function ModelVisionSwitch({ modelId, row, onSaved }: ModelVisionSwitchProps) {
    const { t } = useTranslation('model')
    const [saving, setSaving] = useState(false)
    const handleSave = async (vision: boolean) => {
        if (saving || !row?.can_edit || row.status !== 'available') return
        setSaving(true)
        try {
            await saveModelVision(modelId, vision)
            await onSaved()
        } catch (error) {
            showApiError(error)
        } finally {
            setSaving(false)
        }
    }
    // The off switch already says "no images"; only the reason is extra, so it goes in a hint to keep the cell on one line.
    const reason = row?.status !== 'available' ? null
        // can_edit is false only for a model shared in from another tenant whose owner has images off.
        : !row.owner_vision && !row.can_edit ? t('model.visionOwnerDisabled')
            : row.source === 'local_restriction' ? t('model.visionLocalRestriction') : null
    return <div className="inline-flex items-center gap-1 whitespace-nowrap">
        <Switch checked={row?.effective ?? false} loading={saving}
            disabled={saving || !row || !row.can_edit || row.status !== 'available'}
            aria-label={t('model.supportsImages')} onCheckedChange={handleSave} />
        {reason && <ModelFieldHint content={reason} />}
    </div>
}
