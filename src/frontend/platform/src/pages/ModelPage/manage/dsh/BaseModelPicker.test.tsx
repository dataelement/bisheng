import { render, screen, selectOption, waitFor } from '@/test/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import {
    getCreditSettings, saveCreditSettings, type CreditSettings, type ModelPricingRow,
} from '@/controllers/API/modelPricing'
import { locationContext } from '@/contexts/locationContext'
import userEvent from '@testing-library/user-event'
import { BaseModelPicker } from './BaseModelPicker'

vi.mock('react-i18next', () => ({
    useTranslation: () => ({
        t: (key: string, args?: Record<string, string>) => key === 'dsh.pricing.baseModelOption' ? `${args?.model} (${args?.provider})` : key,
    }),
}))
vi.mock('@/controllers/API/modelPricing', () => ({
    getCreditSettings: vi.fn(),
    saveCreditSettings: vi.fn(),
    getModelPricingRows: vi.fn(async () => []),
}))

const SAVED: CreditSettings = {
    version: 3, currency: 'CNY', credit_value: '0.01', usd_cny_rate: '7.2', base_model_id: null, effective_base_model_id: 46,
}
const row = (model_id: number, hint: ModelPricingRow['hint'], missing = false): ModelPricingRow => ({
    model_id, pricing: null, effective: null, edited: false, missing, hint,
    can_edit: true, read_only: false, source_tenant_id: 1, base_reason: null,
})
const models = [{ id: 46, label: 'Chat default', provider: 'DeepSeek' }, { id: 47, label: 'Local model', provider: 'Ollama' }]

beforeEach(() => {
    vi.resetAllMocks()
    vi.mocked(getCreditSettings).mockResolvedValue(SAVED)
    vi.mocked(saveCreditSettings).mockImplementation(async value => ({ ...value, version: 4, effective_base_model_id: value.base_model_id }))
})

it('saves the chosen base model with the loaded version', async () => {
    const rows = new Map([[46, row(46, { ratio: '1.00', base: true, free: false })], [47, row(47, { ratio: '0.50', base: false, free: false })]])
    render(<BaseModelPicker models={models} rows={rows} />)
    await waitFor(() => expect(getCreditSettings).toHaveBeenCalled())
    expect(screen.queryByRole('status')).toBeNull()
    await selectOption('dsh.pricing.baseModel', 'Local model (Ollama)')
    await waitFor(() => expect(saveCreditSettings).toHaveBeenCalledWith(expect.objectContaining({ version: 3, base_model_id: 47 })))
    expect(await screen.findByLabelText('dsh.pricing.saved')).toBeInTheDocument()
})

it('explains a free base model in one neutral line', async () => {
    const rows = new Map([[46, row(46, { ratio: null, base: true, free: true })]])
    render(<BaseModelPicker models={models} rows={rows} />)
    expect(await screen.findByRole('status')).toHaveTextContent('dsh.pricing.baseNoPrice')
    expect(screen.queryByRole('alert')).toBeNull()
})

it('does not offer a model without a price as the base', async () => {
    const user = userEvent.setup()
    const rows = new Map([[46, row(46, { ratio: '1.00', base: true, free: false })], [47, row(47, { ratio: null, base: false, free: true })]])
    render(<BaseModelPicker models={models} rows={rows} />)
    await waitFor(() => expect(getCreditSettings).toHaveBeenCalled())
    await user.click(screen.getByLabelText('dsh.pricing.baseModel'))
    expect(await screen.findByRole('option', { name: /Local model \(Ollama\)/ })).toHaveAttribute('aria-disabled', 'true')
})

it('explains a rejected base model instead of "invalid request"', async () => {
    vi.mocked(saveCreditSettings).mockRejectedValue({ status_code: 26101 })
    render(<BaseModelPicker models={models} rows={new Map()} />)
    await waitFor(() => expect(getCreditSettings).toHaveBeenCalled())
    await selectOption('dsh.pricing.baseModel', 'Local model (Ollama)')
    expect(await screen.findByRole('alert')).toHaveTextContent('dsh.pricing.baseNeedsPrice')
})

it('names the owner tenant only on a multi-tenant deployment', async () => {
    vi.mocked(getCreditSettings).mockResolvedValue({ ...SAVED, base_reason: 'base_price_missing' })
    const { unmount } = render(<BaseModelPicker models={models} rows={new Map()} />)
    expect(await screen.findByRole('status')).toHaveTextContent('dsh.pricing.baseNoPrice')
    unmount()
    render(<locationContext.Provider value={{ appConfig: { multiTenantEnabled: true } } as never}>
        <BaseModelPicker models={models} rows={new Map()} />
    </locationContext.Provider>)
    expect(await screen.findByRole('status')).toHaveTextContent('model:model.basePriceMissing')
})

it('shows a conflict without changing the selection', async () => {
    vi.mocked(saveCreditSettings).mockRejectedValue({ status_code: 26130 })
    render(<BaseModelPicker models={models} rows={new Map()} />)
    await waitFor(() => expect(getCreditSettings).toHaveBeenCalled())
    await selectOption('dsh.pricing.baseModel', 'Local model (Ollama)')
    expect(await screen.findByRole('alert')).toHaveTextContent('dsh.pricing.conflict')
})

it('tells same-named models apart by their provider', async () => {
    const relays = [
        { id: 935, label: 'deepseek-v4.1-flash', provider: 'Qwen' },
        { id: 1143, label: 'deepseek-v4.1-flash', provider: 'Bailian relay' },
    ]
    render(<BaseModelPicker models={relays} rows={new Map()} />)
    await waitFor(() => expect(getCreditSettings).toHaveBeenCalled())
    await selectOption('dsh.pricing.baseModel', 'deepseek-v4.1-flash (Bailian relay)')
    await waitFor(() => expect(saveCreditSettings).toHaveBeenCalledWith(expect.objectContaining({ base_model_id: 1143 })))
})
