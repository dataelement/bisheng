import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { ContextType } from "react"
import { LocationProvider, locationContext } from '@/contexts/locationContext'
import DailyChatDetail from './dailyChatDetail'

const mock = vi.hoisted(() => ({ history: vi.fn(), source: vi.fn(), resolve: vi.fn(), workstation: vi.fn(), error: vi.fn() }))
vi.mock('@/controllers/request', async original => ({ ...await original<typeof import('@/controllers/request')>(), showApiError: mock.error }))
vi.mock('@/controllers/API', () => ({
    getChatHistoryApi: mock.history,
    getAppConfig: vi.fn().mockResolvedValue({}),
    getWorkstationConfigApi: mock.workstation,
    resolveCitationDetails: mock.resolve,
    getCitationDetail: vi.fn().mockResolvedValue(null),
    getCitationUnresolvedReason: vi.fn(),
}))
vi.mock('@/pages/ChatAppPage/components/ResouceModal', async () => {
    const React = await import('react')
    return { default: React.forwardRef((_, ref) => { React.useImperativeHandle(ref, () => ({ openModal: mock.source })); return null }) }
})
afterEach(() => { cleanup(); mock.history.mockReset(); vi.clearAllMocks(); vi.unstubAllGlobals() })

it('shows an empty conversation after a successful history read', async () => {
    mock.history.mockResolvedValue([])
    render(<MemoryRouter initialEntries={['/log/chatlog/chat-1']}><Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes></MemoryRouter>)
    expect(await screen.findByText('log.sessionNoMessages')).toBeVisible()
    expect(screen.queryByText('log.sessionMessagesLoadFailed')).not.toBeInTheDocument()
    expect(mock.error).not.toHaveBeenCalled()
})

it('distinguishes a failed request from an empty conversation and allows retry', async () => {
    const failure = new Error('history unavailable')
    mock.history.mockRejectedValueOnce(failure).mockResolvedValueOnce([])
    render(<MemoryRouter initialEntries={['/log/chatlog/chat-1']}><Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes></MemoryRouter>)
    expect(await screen.findByText('log.sessionMessagesLoadFailed')).toBeVisible()
    expect(screen.queryByText('log.sessionNoMessages')).not.toBeInTheDocument()
    expect(mock.error).toHaveBeenCalledOnce()
    expect(mock.error).toHaveBeenCalledWith(failure)
    fireEvent.click(screen.getByRole('button', { name: 'log.retryMessages' }))
    expect(await screen.findByText('log.sessionNoMessages')).toBeVisible()
    expect(mock.history).toHaveBeenCalledTimes(2)
})

it.each([
    ['https://files.example/icon.png', 'https://files.example/icon.png'],
    ['object/public/icon.png?X-Amz-Signature=a%2Bb', '/console/object/public/icon.png?X-Amz-Signature=a%2Bb'],
    ['/console/object/public/icon.png', '/console/object/public/icon.png'],
])('resolves assistant avatar %s and falls back when it fails to load', async (image, expectedSrc) => {
    vi.stubGlobal('__APP_ENV__', { BASE_URL: '/console' })
    mock.workstation.mockResolvedValue({ assistantIcon: { enabled: true, image } })
    mock.history.mockResolvedValue([
        { messageId: 'a1', isCreatedByUser: false, sender: 'Assistant', text: 'Final answer' },
        { messageId: 'a2', isCreatedByUser: false, sender: 'Assistant', text: 'Second answer' },
    ])
    const { container } = render(
        <LocationProvider>
            <MemoryRouter initialEntries={['/log/chatlog/chat-1']}>
                <Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes>
            </MemoryRouter>
        </LocationProvider>,
    )

    const images = await screen.findAllByAltText('')
    expect(images).toHaveLength(2)
    for (const avatar of images) expect(avatar).toHaveAttribute('src', expectedSrc)
    fireEvent.error(images[0])
    expect(screen.queryByAltText('')).not.toBeInTheDocument()
    expect(container.querySelectorAll('svg.lucide-bot')).toHaveLength(2)
})

it('keeps daily JSON history, reasoning toggle, errors and source-modal payloads', async () => {
    const avatar = '/object/public/avatar/14/history.png?signature=example'
    mock.history.mockResolvedValue([
        { messageId: 'q1', isCreatedByUser: true, user_name: 'Alice', user_avatar: avatar, text: '{"query":"Original question"}' },
        { messageId: 'a1', isCreatedByUser: false, sender: 'Assistant', source: 1, text: '{"msg":"Final answer","events":[{"type":"thinking","content":"Reasoning details"}]}' },
        { messageId: 'a2', isCreatedByUser: false, sender: 'Assistant', text: '{"content":"Older answer","reasoning_content":"Older reasoning"}' },
        { messageId: 'e1', isCreatedByUser: false, sender: 'Assistant', text: 'Model failed', error: true },
    ])
    render(<MemoryRouter initialEntries={['/log/chatlog/chat-1']}><Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes></MemoryRouter>)
    await screen.findByText('Original question')
    const senderImage = screen.getByAltText('')
    expect(senderImage).toHaveAttribute('src', avatar)
    fireEvent.error(senderImage)
    expect(screen.getByText('A')).toBeInTheDocument()
    expect(screen.getByText('Final answer')).toBeVisible()
    expect(screen.getByText('Older answer')).toBeVisible()
    expect(screen.getByText('Model failed')).toBeVisible()
    expect(screen.queryByText('Reasoning details')).not.toBeInTheDocument()
    const thinking = screen.getAllByRole('button', { name: 'log.thinkingContent' })[0]
    fireEvent.click(thinking)
    expect(thinking).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('Reasoning details')).toBeVisible()
    fireEvent.click(thinking)
    expect(screen.queryByText('Reasoning details')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'chat.source' }))
    await waitFor(() => expect(mock.source).toHaveBeenCalledWith({ chatId: 'chat-1', messageId: 'a1', message: ':::thinking\nReasoning details\n:::\nFinal answer' }))
})

it('renders a citation badge and reference entry from the answer marker', async () => {
    mock.resolve.mockResolvedValue([{ citationId: 'websearch_232d45ee', type: 'web', sourcePayload: { title: 'Weather', url: 'https://weather.example' } }])
    mock.history.mockResolvedValue([
        { messageId: 'q1', isCreatedByUser: true, user_name: 'AD', text: 'Weather document' },
        { messageId: 'a1', isCreatedByUser: false, sender: 'gpt-5.6-terra', text: 'The document covers the city weather.\ue200websearch_232d45ee:1\ue202' },
    ])
    render(<MemoryRouter initialEntries={['/log/chatlog/chat-1']}><Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes></MemoryRouter>)
    const badge = await screen.findByRole('button', { name: 'shared:app_chat.citation.badge_aria' })
    expect(badge).toHaveAttribute('data-citation-id', 'websearch_232d45ee')
    expect(badge).toHaveTextContent('1')
    expect(screen.getByRole('button', { name: 'shared:citations.com_message.source_panel_label' })).toBeVisible()
    await waitFor(() => expect(mock.resolve).toHaveBeenCalledWith(['websearch_232d45ee']))
    expect(screen.getAllByRole('button', { name: 'shared:citations.com_message.source_panel_label' })).toHaveLength(1)
})

it('shows the commercial privacy shield beside the affected question', async () => {
    mock.workstation.mockResolvedValue({ assistantIcon: { enabled: false } })
    mock.history.mockResolvedValue([
        { messageId: 'q1', isCreatedByUser: true, user_name: 'Alice', text: 'Original question',
            privacyAudit: [{ request_id: 'privacy-request', sent: true, question_hits: 1,
                hits: [{ kind: 'EMAIL', action: 'warn', preview: '***', length: 10 }] }] },
    ])
    const value = { appConfig: { isPro: true } } as ContextType<typeof locationContext>
    render(<locationContext.Provider value={value}><MemoryRouter initialEntries={['/log/chatlog/chat-1']}>
        <Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes>
    </MemoryRouter></locationContext.Provider>)
    await waitFor(() => expect(screen.getByText('Original question')).toBeVisible())
    fireEvent.click(await screen.findByText(/privacy.messageHits/))
    expect(screen.getByText(/privacy-request/)).toBeVisible()
    expect(screen.getByText(/privacy.originalSent/)).toBeVisible()
})

it('shows the dislike comment under the rated answer only', async () => {
    mock.history.mockResolvedValue([
        { messageId: 'a1', isCreatedByUser: false, sender: 'Assistant', text: 'First', liked: 2, remark: 'Wrong figure' },
        { messageId: 'a2', isCreatedByUser: false, sender: 'Assistant', text: 'Second', liked: 0, remark: 'Withdrawn' },
        { messageId: 'a3', isCreatedByUser: false, sender: 'Assistant', text: 'Third', liked: 2 },
    ])
    render(<MemoryRouter initialEntries={['/log/chatlog/chat-1']}><Routes><Route path="/log/chatlog/:cid" element={<DailyChatDetail />} /></Routes></MemoryRouter>)
    expect(await screen.findByText('Wrong figure')).toBeVisible()
    expect(screen.queryByText('Withdrawn')).not.toBeInTheDocument()
    expect(screen.getAllByRole('note')).toHaveLength(2)
    expect(screen.getByText('log.noDislikeComment')).toBeVisible()
})
