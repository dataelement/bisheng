import { Button, Tag, Tooltip } from '@bisheng/ui'
import type { ModelPricingRow, PricingCurrency } from '@/controllers/API/modelPricing'
import { Outlined } from 'bisheng-icons'
import { ModelFieldHint } from '../ModelFieldHint'
import { useTranslation } from 'react-i18next'

export const currencyKey = (currency: PricingCurrency) =>
    currency === 'USD' ? 'dsh.pricing.currencyUSD' : 'dsh.pricing.currencyCNY'

const Empty = () => <span className="text-muted-foreground">—</span>

interface CreditRatioCellProps {
    row?: ModelPricingRow
}

export function CreditRatioCell({ row }: CreditRatioCellProps) {
    const { t } = useTranslation()
    if (!row) return <Empty />
    const { ratio, base, free } = row.hint
    return <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
        {free
            ? <Tag size="small" color="success">{t('dsh.pricing.free')}</Tag>
            : <span className="tabular-nums">{ratio ? `${ratio}x` : '—'}</span>}
        {base && <Tag size="small" color="brand">{t('dsh.pricing.base')}</Tag>}
    </span>
}

interface PriceSummaryCellProps {
    row?: ModelPricingRow
    modelName: string
    onEdit: () => void
}

const currencySymbol = (currency: PricingCurrency) => currency === 'USD' ? '$' : '¥'

/** One line per row: the price itself is the edit entry, so each row has no separate "edit" link. */
export function PriceSummaryCell({ row, modelName, onEdit }: PriceSummaryCellProps) {
    const { t } = useTranslation()
    if (!row) return <Empty />
    const readOnly = row.read_only || row.can_edit === false
    const editLabel = `${t('dsh.pricing.editPrice')} · ${modelName}`
    if (row.missing || !row.effective) {
        return <span className="inline-flex items-center gap-1 whitespace-nowrap">
            <Tooltip content={t('dsh.pricing.missingHelp')}>
                <span tabIndex={0} className="inline-flex rounded outline-none focus-visible:shadow-focus">
                    <Tag size="small" color="danger">{t('dsh.pricing.missingTag')}</Tag>
                </span>
            </Tooltip>
            {readOnly
                ? <ModelFieldHint content={t('model:model.sharedPriceReadonly')} />
                : <Tooltip content={t('dsh.pricing.editPrice')}>
                    <Button variant="text" color="default" size="small" iconOnly aria-label={editLabel} onClick={onEdit}>
                        <Outlined.Edit className="text-text-3" />
                    </Button>
                </Tooltip>}
        </span>
    }
    const { input, output, currency } = row.effective
    const symbol = currencySymbol(currency)
    const amount = <span className="tabular-nums">{symbol}{input} / {symbol}{output}</span>
    const summary = t('dsh.pricing.priceSummary', { input, output, currency: t(currencyKey(currency)) })
    return <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
        {readOnly
            ? <>
                <Tooltip content={summary}><span tabIndex={0} className="rounded outline-none focus-visible:shadow-focus">{amount}</span></Tooltip>
                <ModelFieldHint content={t('model:model.sharedPriceReadonly')} />
            </>
            : <Tooltip content={summary}>
                <Button variant="text" color="default" size="small" className="-mx-2 gap-1" aria-label={editLabel} onClick={onEdit}>
                    {amount}
                    <Outlined.Edit className="text-text-3" />
                </Button>
            </Tooltip>}
        {row.pricing?.source === 'DEFAULT' && <Tooltip content={t('model:model.pricing.statusDefault')}>
            <span tabIndex={0} className="inline-flex rounded outline-none focus-visible:shadow-focus">
                <Tag size="small" color="warning">{t('dsh.pricing.defaultTag')}</Tag>
            </span>
        </Tooltip>}
    </span>
}
