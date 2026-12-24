import { render, screen, waitFor } from '@/test/test-utils'
import userEvent from '@testing-library/user-event'
import { toast } from '@bisheng/ui'
import { beforeEach, expect, it, vi } from 'vitest'
import { getCreditSettings, saveCreditSettings, type CreditSettings } from '@/controllers/API/modelPricing'
import { CreditConversion } from './CreditConversion'

vi.mock('react-i18next', () => ({
    useTranslation: () => ({
        t: (key: string, values?: Record<string, unknown>) => values ? `${key}(${Object.values(values).join('|')})` : key,
    }),
}))
vi.mock('@/controllers/API/modelPricing', () => ({
    getCreditSettings: vi.fn(),
    saveCreditSettings: vi.fn(),
    getModelPricingRows: vi.fn(async () => []),
}))

const SAVED: CreditSettings = {
    version: 3, currency: 'CNY', credit_value: '0.01', usd_cny_rate: '7.2', base_model_id: 46, effective_base_model_id: 46,
}

beforeEach(() => {
    vi.resetAllMocks()
    vi.spyOn(toast, 'show').mockImplementation(() => '')
    vi.mocked(getCreditSettings).mockResolvedValue(SAVED)
    vi.mocked(saveCreditSettings).mockImplementation(async value => ({ ...value, version: value.version + 1 }))
})

async function openDialog() {
    const user = userEvent.setup()
    render(<CreditConversion />)
    await user.click(await screen.findByRole('button', { name: 'dsh.creditsPage.editConversion' }))
    return user
}

it('shows the conversion as one line with no form or save button on the page (AC-06)', async () => {
    render(<CreditConversion />)
    expect(await screen.findByText('dsh.pricing.creditValueHelp(0.01|dsh.pricing.currencyCNY)')).toBeInTheDocument()
    expect(screen.getByText('dsh.creditsPage.rateSummary(7.2)')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'dsh.pricing.save' })).toBeNull()
})

it('saves in the dialog, confirms with a toast and closes (AC-07, AC-09)', async () => {
    const user = await openDialog()
    const save = screen.getByRole('button', { name: 'dsh.pricing.save' })
    expect(save).toBeDisabled()
    const credit = screen.getByRole('textbox', { name: 'dsh.pricing.creditValue' })
    await user.clear(credit)
    await user.type(credit, '0.02')
    await user.click(save)
    await waitFor(() => expect(saveCreditSettings).toHaveBeenCalledWith({ ...SAVED, credit_value: '0.02' }))
    expect(toast.show).toHaveBeenCalledWith({ type: 'success', message: 'dsh.creditsPage.conversionSaved' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.queryByText('dsh.pricing.saved')).toBeNull()
})

it('explains a currency switch inside the dialog instead of a second confirm (AC-08)', async () => {
    const user = await openDialog()
    expect(screen.queryByText(/dsh.creditsPage.switchCurrencyNotice/)).toBeNull()
    await user.click(screen.getByRole('radio', { name: 'dsh.pricing.currencyUSD' }))
    expect(screen.getByText(/dsh.creditsPage.switchCurrencyNotice/)).toBeInTheDocument()
    expect(screen.getAllByRole('dialog')).toHaveLength(1)
})

it('keeps the dialog and the typed values on a conflict (AC-10)', async () => {
    vi.mocked(saveCreditSettings).mockRejectedValue({ status_code: 26130 })
    const user = await openDialog()
    const rate = screen.getByRole('textbox', { name: 'dsh.pricing.rate' })
    await user.clear(rate)
    await user.type(rate, '7.3')
    await user.click(screen.getByRole('button', { name: 'dsh.pricing.save' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(rate).toHaveValue('7.3')
    expect(toast.show).not.toHaveBeenCalled()
})

it('rejects values outside the server range', async () => {
    const user = await openDialog()
    const credit = screen.getByRole('textbox', { name: 'dsh.pricing.creditValue' })
    await user.clear(credit)
    await user.type(credit, '101')
    expect(screen.getByText('dsh.pricing.creditValueInvalid')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'dsh.pricing.save' })).toBeDisabled()
})
