import { act, fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import WorkbenchModel from './WorkbenchModel'
const mocks = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn(), message: vi.fn(), t: (key: string) => key, dshEnabled: true, visibility: vi.fn() }))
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
vi.mock('@/controllers/API/dshUnified', () => ({ getModelVisibility: mocks.visibility }))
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
    mocks.visibility.mockResolvedValue({ version: 1, everyone: true, subjects: [] })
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

it('shows the tenant default above the table and keeps only the task default in other settings', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    expect(screen.getByRole('combobox', { name: 'model.defaultModel' })).toBeInTheDocument()
    expect(screen.getByText('model.defaultModelHelp')).toBeInTheDocument()
    expect(screen.getAllByLabelText('model.linsightDefaultModel').length).toBeGreaterThan(0)
    expect(screen.queryByLabelText('model.dailyDefaultModel')).not.toBeInTheDocument()
})

it('warns without blocking save when the default model is not visible to everyone', async () => {
    mocks.visibility.mockResolvedValue({ version: 2, everyone: false, subjects: [{ kind: 'ROLE', id: 3 }] })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    expect(await screen.findByText('model.defaultModelPartiallyVisible')).toBeInTheDocument()
    expect(mocks.visibility).toHaveBeenCalledWith(99, expect.anything())
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ chat_default_model_id: '99' })))
})

it('clears the tenant default', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    const picker = screen.getByRole('combobox', { name: 'model.defaultModel' })
    fireEvent.click(within(picker).getByRole('button', { name: 'sharedUi.clear' }))
    expect(screen.queryByText('model.defaultModelPartiallyVisible')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ chat_default_model_id: null })))
})

it('adds a newly chosen default to the saved selectable catalog', async () => {
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByRole('combobox', { name: 'model.defaultModel' }))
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

it('names models in the default picker as employees see them, leaving other pickers alone', async () => {
    mocks.get.mockResolvedValue({ data: { ...config, models: [...config.models, { id: '7', displayName: 'Shown seven' }] } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    expect(screen.getByRole('combobox', { name: 'model.defaultModel' })).toHaveTextContent('Hidden')
    fireEvent.click(screen.getByRole('combobox', { name: 'model.defaultModel' }))
    fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
    expect(await screen.findByText('Shown seven')).toBeInTheDocument()
    expect(screen.queryByText('New model')).not.toBeInTheDocument()
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' })
    fireEvent.click(screen.getByText('model.otherModelSettings'))
    fireEvent.click(screen.getByRole('combobox', { name: 'model.linsightDefaultModel' }))
    fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
    expect(await screen.findByText('New model')).toBeInTheDocument()
})

it('locks the default model picker while the page saves', async () => {
    let finish: () => void = () => undefined
    mocks.save.mockImplementation(() => new Promise<void>(resolve => { finish = resolve }))
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'model.defaultModel' })).toHaveAttribute('aria-disabled', 'true'))
    await act(async () => finish())
})
