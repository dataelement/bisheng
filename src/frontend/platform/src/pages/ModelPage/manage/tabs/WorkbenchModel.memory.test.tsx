import { fireEvent, render, screen, waitFor, within } from '@/test/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import en from '../../../../../public/locales/en-US/model.json'
import ja from '../../../../../public/locales/ja/model.json'
import zh from '../../../../../public/locales/zh-Hans/model.json'
import WorkbenchModel from './WorkbenchModel'

// F132 AC-106: the memory consolidation model lives in the workbench section of the system model settings.
const mocks = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn(), message: vi.fn(), t: (key: string) => key }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }))
vi.mock('@/hooks/useDshBrowserConfig', () => ({ useDshBrowserConfig: () => ({ config: { enabled: true } }) }))
vi.mock('@bisheng/ui', async (importOriginal) => ({
    ...await importOriginal<typeof import('@bisheng/ui')>(),
    toast: { show: mocks.message },
}))
vi.mock('@/controllers/API/finetune', () => ({ getLinsightModelEnvelope: mocks.get, updateLinsightModelConfig: mocks.save }))
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }))
vi.mock('..', () => ({ useModel: () => ({ llmOptions: [{ value: 'provider', label: 'Provider', children: [{ value: '42', label: 'Original' }, { value: '7', label: 'Memory model' }] }], embeddings: [], asrModel: [], ttsModel: [] }) }))
vi.mock('../dsh/ModelVisionSwitch', () => ({ ModelVisionSwitch: () => null }))
vi.mock('../dsh/ModelMultiplierInput', () => ({ ModelMultiplierInput: () => null }))
vi.mock('../dsh/ModelAccessDialog', () => ({ ModelAccessDialog: () => null }))
vi.mock('@/controllers/API/dshUnified', () => ({ getModelVisibility: vi.fn(async () => ({ version: 1, everyone: true, subjects: [] })) }))

const config = {
    models: [{ id: '42', displayName: 'Original' }],
    embedding_model: { id: '3' }, chat_default_model_id: '42', linsight_default_model_id: '42',
}
const data = [{ id: 1, name: 'Provider', models: [{ id: 42, model_name: 'vendor', model_type: 'llm', online: true }] }]

beforeEach(() => {
    vi.clearAllMocks()
    mocks.save.mockResolvedValue(true)
})

describe('memory consolidation model (AC-106)', () => {
    it('saves the chosen model as memory_llm', async () => {
        mocks.get.mockResolvedValue({ data: config })
        render(<WorkbenchModel data={data} onBack={vi.fn()} />)
        await screen.findByRole('button', { name: 'model.save' })
        fireEvent.click(screen.getByText('model.otherModelSettings'))
        fireEvent.click(screen.getByRole('combobox', { name: 'model.memoryLlm' }))
        fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
        fireEvent.click((await screen.findAllByText('Memory model')).at(-1)!)
        fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ memory_llm: { id: '7' } })))
    })

    it('keeps a saved value and sends null when nothing is selected', async () => {
        mocks.get.mockResolvedValue({ data: { ...config, memory_llm: { id: '7' } } })
        const { unmount } = render(<WorkbenchModel data={data} onBack={vi.fn()} />)
        await screen.findByRole('button', { name: 'model.save' })
        fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ memory_llm: { id: '7' } })))
        unmount()

        mocks.save.mockClear()
        mocks.get.mockResolvedValue({ data: config })
        render(<WorkbenchModel data={data} onBack={vi.fn()} />)
        await screen.findByRole('button', { name: 'model.save' })
        fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ memory_llm: null })))
    })

    it('ships the label and hint in three languages', () => {
        // "Memory organization model" in zh-Hans, built from code points to keep source free of CJK literals.
        expect(zh.model.memoryLlm).toBe(String.fromCodePoint(0x8bb0, 0x5fc6, 0x6574, 0x7406, 0x6a21, 0x578b))
        for (const locale of [zh, en, ja]) {
            expect(locale.model.memoryLlm.length).toBeGreaterThan(0)
            expect(locale.model.memoryLlmTooltip.length).toBeGreaterThan(0)
        }
    })
})

it('saves the assistant optimizer together with another workbench setting', async () => {
    mocks.get.mockResolvedValue({ data: { ...config, assistant_optimization_model_id: 42 } })
    render(<WorkbenchModel data={data} onBack={vi.fn()} />)
    await screen.findByRole('button', { name: 'model.save' })
    fireEvent.click(screen.getByText('model.otherModelSettings'))
    for (const field of ['model.assistantAutoOptimizationModel', 'model.memoryLlm']) {
        fireEvent.click(screen.getByRole('combobox', { name: field }))
        fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
        fireEvent.click((await screen.findAllByText('Memory model')).at(-1)!)
    }
    expect(mocks.save).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
    await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({
        assistant_optimization_model_id: 7, memory_llm: { id: '7' },
    })))
    expect(mocks.save).toHaveBeenCalledTimes(1)
})

describe('memory consolidation prompt (v3.2.0-beta2 F023)', () => {
    const stored = { ...config, memory_llm: { id: '7' }, assistant_optimization_model_id: 42, default_memory_prompt: 'built-in' }
    const openDialog = async () => {
        await screen.findByRole('button', { name: 'model.save' })
        fireEvent.click(screen.getByText('model.otherModelSettings'))
        fireEvent.click(screen.getByRole('button', { name: 'model.editPromptButton' }))
        const dialog = await screen.findByRole('dialog')
        return { dialog, editor: within(dialog).getByRole('textbox') }
    }

    it('shows the built-in prompt, and saves only the prompt on top of the stored settings', async () => {
        mocks.get.mockResolvedValue({ data: stored })
        render(<WorkbenchModel data={data} onBack={vi.fn()} />)
        await screen.findByRole('button', { name: 'model.save' })
        fireEvent.click(screen.getByText('model.otherModelSettings'))
        // An unsaved edit elsewhere on the page.
        fireEvent.click(screen.getByRole('combobox', { name: 'model.sessionTitleGenerationModel' }))
        fireEvent.click((await screen.findAllByText('Provider')).at(-1)!)
        fireEvent.click((await screen.findAllByText('Memory model')).at(-1)!)

        fireEvent.click(screen.getByRole('button', { name: 'model.editPromptButton' }))
        const dialog = await screen.findByRole('dialog')
        const editor = within(dialog).getByRole('textbox')
        expect(editor).toHaveValue('built-in')
        fireEvent.change(editor, { target: { value: 'record business terms' } })
        fireEvent.click(within(dialog).getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
        const sent = mocks.save.mock.calls[0][0]
        expect(sent).toMatchObject({ memory_prompt: 'record business terms', memory_llm: { id: '7' }, models: config.models })
        expect(sent.chat_title_llm).toBeUndefined()
        expect(sent).not.toHaveProperty('assistant_optimization_model_id')
        expect(sent).not.toHaveProperty('default_memory_prompt')

        // The page save keeps both the saved prompt and the earlier unsaved edit.
        fireEvent.click(screen.getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(mocks.save).toHaveBeenCalledTimes(2))
        expect(mocks.save.mock.calls[1][0]).toMatchObject({ memory_prompt: 'record business terms', chat_title_llm: { id: '7' } })
    })

    it('restores the built-in prompt into the editor and saves it only on confirmation', async () => {
        mocks.get.mockResolvedValue({ data: { ...stored, memory_prompt: 'custom' } })
        render(<WorkbenchModel data={data} onBack={vi.fn()} />)
        const { dialog, editor } = await openDialog()
        expect(editor).toHaveValue('custom')
        fireEvent.click(within(dialog).getByRole('button', { name: 'model.restoreDefaultPrompt' }))
        expect(editor).toHaveValue('built-in')
        expect(mocks.save).not.toHaveBeenCalled()
        fireEvent.click(within(dialog).getByRole('button', { name: 'model.save' }))
        await waitFor(() => expect(mocks.save).toHaveBeenCalledWith(expect.objectContaining({ memory_prompt: 'built-in' })))
    })

    it('ships the prompt copy in three languages', () => {
        for (const { model } of [zh, en, ja]) {
            for (const text of [model.memoryPrompt, model.memoryPromptHint, model.restoreDefaultPrompt]) expect(text.length).toBeGreaterThan(0)
        }
    })
})
