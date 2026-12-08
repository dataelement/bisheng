import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AppChatDetail from './appChatDetail'

const mock = vi.hoisted(() => ({
    get: vi.fn(), error: vi.fn(),
    assistantHistory: vi.fn(), assistantMore: vi.fn(), assistantChange: vi.fn(), assistantClear: vi.fn(),
    workflowHistory: vi.fn(), workflowMore: vi.fn(), workflowChange: vi.fn(), workflowClear: vi.fn(),
}))
vi.mock('@/controllers/request', () => ({ default: { get: mock.get }, showApiError: mock.error }))
vi.mock('@/components/bs-comp/chatComponent/messageStore', () => ({
    MessageStoreProvider: ({ children }: { children: ReactNode }) => children,
    useMessageStore: () => ({
        loadHistoryMsg: mock.assistantHistory, loadMoreHistoryMsg: mock.assistantMore,
        changeChatId: mock.assistantChange, clearMsgs: mock.assistantClear,
    }),
}))
vi.mock('@/pages/BuildPage/flow/FlowChat/messageStore', () => ({
    MessageStoreProvider: ({ children }: { children: ReactNode }) => children,
    useMessageStore: () => ({
        loadHistoryMsg: mock.workflowHistory, loadMoreHistoryMsg: mock.workflowMore,
        changeChatId: mock.workflowChange, clearMsgs: mock.workflowClear,
    }),
}))
vi.mock('@/components/bs-comp/chatComponent/MessagePanne', () => ({
    default: ({ chat, logo, loadMore }: { chat?: { name: string }; logo: ReactNode; loadMore: () => void }) =>
        <section aria-label="Assistant history">{logo}<span>{chat?.name}</span><button onClick={loadMore}>Older messages</button></section>,
}))
vi.mock('@/pages/BuildPage/flow/FlowChat/ChatMessages', () => ({
    default: ({ logo, loadMore }: { logo: ReactNode; loadMore: () => void }) =>
        <section aria-label="Workflow history">{logo}<button onClick={loadMore}>Older messages</button></section>,
}))

afterEach(cleanup)
beforeEach(() => {
    vi.resetAllMocks()
    mock.get.mockImplementation((url: string) => url.startsWith('/api/v1/chat/info?')
        ? Promise.resolve({ flow_name: 'Archived application', flow_logo: '/archived.png' })
        : Promise.reject(new Error('Assistant does not exist')))
})

function setup(type = 5) {
    return render(<MemoryRouter initialEntries={[`/log/chatlog/deleted-app/chat-1/${type}`]}>
        <Routes><Route path="/log/chatlog/:fid/:cid/:type" element={<AppChatDetail />} /></Routes>
        <Link to="/log/chatlog/next-app/chat-2/5">Next conversation</Link>
    </MemoryRouter>)
}

it.each([5, 10])('reads session metadata without querying the deleted application for type %s', async type => {
    setup(type)
    expect(await screen.findByRole('img')).toHaveAttribute('src', '/archived.png')
    expect(mock.get).toHaveBeenCalledExactlyOnceWith('/api/v1/chat/info?chat_id=chat-1')
    const history = type === 5 ? mock.assistantHistory : mock.workflowHistory
    const otherHistory = type === 5 ? mock.workflowHistory : mock.assistantHistory
    expect(history).toHaveBeenCalledWith('deleted-app', 'chat-1', { appendHistory: true, lastMsg: '' })
    expect(otherHistory).not.toHaveBeenCalled()
    expect(mock.assistantChange).toHaveBeenCalledWith('chat-1')
    expect(mock.workflowChange).toHaveBeenCalledWith('chat-1')
    fireEvent.click(screen.getByRole('button', { name: 'Older messages' }))
    expect(type === 5 ? mock.assistantMore : mock.workflowMore).toHaveBeenCalledWith('deleted-app', true)
    expect(mock.error).not.toHaveBeenCalled()
    if (type === 5) expect(screen.getByText('Archived application')).toBeVisible()
})

it('keeps history available when session metadata is empty', async () => {
    mock.get.mockResolvedValue(null)
    setup()
    await waitFor(() => expect(mock.get).toHaveBeenCalledExactlyOnceWith('/api/v1/chat/info?chat_id=chat-1'))
    expect(screen.getByRole('region', { name: 'Assistant history' })).toBeVisible()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    expect(mock.assistantHistory).toHaveBeenCalled()
    expect(mock.error).not.toHaveBeenCalled()
})

it('reports genuine metadata failures while still loading the history', async () => {
    const error = new Error('Session access denied')
    mock.get.mockRejectedValue(error)
    setup()
    await waitFor(() => expect(mock.error).toHaveBeenCalledWith(error))
    expect(mock.assistantHistory).toHaveBeenCalled()
    expect(screen.getByRole('region', { name: 'Assistant history' })).toBeVisible()
})

it('does not apply metadata from a conversation that has been closed', async () => {
    let completeOld: (value: { flow_name: string; flow_logo: string }) => void = () => undefined
    mock.get.mockImplementation((url: string) => url.endsWith('chat-1')
        ? new Promise(resolve => { completeOld = resolve })
        : Promise.resolve({ flow_name: 'Next application', flow_logo: '/next.png' }))
    setup()
    fireEvent.click(screen.getByRole('link', { name: 'Next conversation' }))
    expect(await screen.findByText('Next application')).toBeVisible()
    await act(async () => { completeOld({ flow_name: 'Old application', flow_logo: '/old.png' }) })
    expect(screen.queryByText('Old application')).not.toBeInTheDocument()
    expect(screen.getByRole('img')).toHaveAttribute('src', '/next.png')
    expect(mock.assistantClear).toHaveBeenCalled()
    expect(mock.workflowClear).toHaveBeenCalled()
})
