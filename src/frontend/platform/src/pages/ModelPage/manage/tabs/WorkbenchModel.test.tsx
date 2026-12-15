import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import WorkbenchModel from './WorkbenchModel'
const mocks = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn(), message: vi.fn(), t: (key: string) => key, dshEnabled: true }))
vi.mock('@/components/bs-icons/loading', () => ({ LoadingIcon: () => null, LoadIcon: () => null }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }))
vi.mock('@/hooks/useDshBrowserConfig', () => ({ useDshBrowserConfig: () => ({ config: { enabled: mocks.dshEnabled } }) }))
vi.mock('@/components/bs-ui/toast/use-toast', () => ({ useToast: () => ({ message: mocks.message }) }))
vi.mock('@bisheng/ui', async (importOriginal) => ({
    ...await importOriginal<typeof import('@bisheng/ui')>(),
    toast: { show: mocks.message },
}))
vi.mock('@/controllers/API/finetune', () => ({ getLinsightModelEnvelope: mocks.get, updateLinsightModelConfig: mocks.save }))
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }))
vi.mock('..', () => ({ useModel: () => ({ llmOptions: [{ value: 'provider', label: 'Provider', children: [{ value: '42', label: 'Original' }, { value: '99', label: 'Hidden' }, { value: '7', label: 'New model' }] }], embeddings: [], asrModel: [], ttsModel: [] }) }))
vi.mock('@/components/bs-ui/select/cascader', () => ({ default: () => null }))
vi.mock('../dsh/ModelVisionSwitch', () => ({ ModelVisionSwitch: () => null }))
vi.mock('@/controllers/API/modelPricing', () => ({
    getModelPricingRows: vi.fn(async () => []),
    getModelVisionRows: vi.fn(async () => []),
    getCreditSettings: vi.fn(async () => ({ version: 1, currency: 'CNY', credit_value: '0.01', usd_cny_rate: '7.2', base_model_id: null })),
    saveCreditSettings: vi.fn(),
}))
vi.mock('../dsh/ModelAccessDialog', () => ({ ModelAccessDialog: () => null }))
const config = {
    models: [{ id: '42', displayName: 'Original', description: 'Retained' }, { id: '99', displayName: 'Hidden' }],
    embedding_model: { id: '3' }, chat_default_model_id: '99', linsight_default_model_id: '42',
    abstract_prompt: 'Keep prompt', knowledge_space_llm: { id: '4' },
}
const data = [{ id: 1, name: 'Provider', models: [{ id: 42, model_name: 'vendor', model_type: 'llm', online: true }] }]
beforeEach(() => {
    vi.clearAllMocks()
    mocks.dshEnabled = true
    mocks.get.mockResolvedValue({ data: config })
    mocks.save.mockResolvedValue(true)
})
it('saves edited names with hidden rows, descriptions and defaults', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    const input = await screen.findByRole('textbox', { name: 'model.displayName · vendor' })
    await waitFor(() => expect(input).toHaveValue('Original'))
    fireEvent.change(input, { target: { value: ' Renamed ' } })
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({
        models: [{ ...config.models[0], displayName: 'Renamed' }, config.models[1]],
        chat_default_model_id: '99', linsight_default_model_id: '42',
        abstract_prompt: 'Keep prompt', knowledge_space_llm: { id: '4' },
    })))
})
it('keeps the draft available after a failed save', async () => {
    mocks.save.mockRejectedValue(new Error('Failed'))
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    const input = await screen.findByRole('textbox', { name: 'model.displayName · vendor' })
    await waitFor(() => expect(input).toHaveValue('Original'))
    fireEvent.change(input, { target: { value: 'Draft' } })
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledOnce())
    await waitFor(() => expect(screen.getByRole('button', { name: 'model.save' })).toBeEnabled())
    expect(input).toHaveValue('Draft')
    expect(mocks.get).toHaveBeenCalledOnce()
    expect(mocks.message).not.toHaveBeenCalledWith(expect.objectContaining({ variant: 'success' }))
})

it('exposes both mode defaults in other model settings', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    expect(screen.getAllByLabelText('model.linsightDefaultModel').length).toBeGreaterThan(0)
    expect(screen.getAllByLabelText('model.dailyDefaultModel').length).toBeGreaterThan(0)
})

it('adds a newly chosen default to the saved selectable catalog', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByText('model.otherModelSettings'))
    fireEvent.click(screen.getByRole('combobox', { name: 'model.dailyDefaultModel' }))
    fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
    fireEvent.click(await screen.findByText('New model'))
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({
        chat_default_model_id: '7',
        models: expect.arrayContaining([expect.objectContaining({ id: '7', displayName: 'New model' })]),
    })))
})

it('saves without any stored model metadata when the desktop module is off', async () => {
    // Online chat models are offered by default, so an empty metadata list is valid.
    mocks.dshEnabled = false
    mocks.get.mockResolvedValue({ data: { ...config, models: [], chat_default_model_id: null } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ models: [] })))
    expect(mocks.message).not.toHaveBeenCalledWith(expect.objectContaining({ type: 'error' }))
})

it('saves without the retired embedding setting or rebuilding confirmation', async () => {
    mocks.get.mockResolvedValue({ data: { ...config, embedding_model: null } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledOnce())
    expect(mocks.save.mock.calls[0][0]).not.toHaveProperty('embedding_model')
    expect(screen.queryByLabelText('model.workVectorModel')).not.toBeInTheDocument()
    expect(screen.queryByText('model.confirmEmbeddingChange')).not.toBeInTheDocument()
})

it('keeps unavailable configured metadata until the administrator explicitly removes it', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    const remove = await screen.findByRole('button', { name: 'model.removeConfiguredModel: Hidden' })
    expect(screen.getByText('Hidden · 99')).toBeInTheDocument()
    expect(mocks.save).not.toHaveBeenCalled()
    fireEvent.click(remove)
    expect(screen.queryByText('Hidden · 99')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({
        models: [config.models[0]], chat_default_model_id: '99',
    })))
})
it('exposes the saved unavailable image-reading reference for an explicit clear', async () => {
    mocks.get.mockResolvedValue({ data: { ...config, image_read_model: { id: '999' } } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByText('model.otherModelSettings'))
    const imagePicker = screen.getByRole('combobox', { name: 'model.imageReadingModel' })
    expect(imagePicker).toHaveTextContent('999')
    fireEvent.click(within(imagePicker).getByRole('button', { name: 'sharedUi.clear' }))
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ image_read_model: null })))
})
it('can replace the saved image-reading reference with an available LLM', async () => {
    mocks.get.mockResolvedValue({ data: { ...config, image_read_model: { id: '999' } } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByText('model.otherModelSettings'))
    fireEvent.click(screen.getByRole('combobox', { name: 'model.imageReadingModel' }))
    fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
    fireEvent.click(await screen.findByText('New model'))
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ image_read_model: { id: '7' } })))
})

vi.mock("./AssistantOptimizationModel", () => ({ AssistantOptimizationModel: () => null }));
