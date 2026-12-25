import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useStore } from 'zustand';
import ChatComponent from '.';
import { createMessageStore } from './messageStore';

let store: ReturnType<typeof createMessageStore>;
vi.mock('./messageStore', async importOriginal => ({
    ...await importOriginal<typeof import('./messageStore')>(),
    useMessageStore: (select?: (state: ReturnType<typeof store.getState>) => unknown) => useStore(store, select ?? (state => state)),
}));
vi.mock('./ChatInput', () => ({ default: () => <input aria-label="composer" /> }));
vi.mock('./CitationReferencesDrawer', () => ({ default: () => null }));
vi.mock('./SourceEntry', () => ({ default: () => null }));
vi.mock('@/pages/ChatAppPage/components/ResouceModal', () => ({ default: () => null }));
vi.mock('../appChat/PlatformVoiceAction', () => ({ PlatformVoiceAction: () => null }));
vi.mock('../appChat/PlatformChatMarkdown', () => ({ PlatformChatMarkdown: ({ content }: { content: string }) => <p>{content}</p> }));
vi.mock('../appChat/AssistantRuntimeAttachments', () => ({ AssistantRuntimeAttachments: () => null }));

const rows = (messages: object[]) => act(() => store.setState({ messages: messages as never }));
const preview = (props: object = {}) => <ChatComponent wsUrl="" onBeforSend={vi.fn()} chat={{ name: 'Sales' }}
    composerAttachments={undefined} intro="What it does" questions={['Top products?'] as never} {...props} />;
const divider = { category: 'divider', message: 'Configuration updated' };
const guide = { category: 'guide', is_bot: true, message: 'Ask me about sales' };
const question = { id: '1', category: 'question', is_bot: false, message: { input: 'Hi' } };

beforeEach(() => { store = createMessageStore(); store.setState({ chatId: 'debug', messages: [], hisMessages: [] }); });
afterEach(cleanup);

it('opens on the introduction, then on the opening message once there is one (AC-12)', () => {
    render(preview());
    expect(screen.getByRole('heading', { name: 'Sales' })).toBeInTheDocument();
    expect(screen.getByText('What it does')).toBeInTheDocument();
    rows([divider, guide]);
    expect(screen.getByText('Ask me about sales')).toBeInTheDocument();
    expect(screen.queryByText('What it does')).not.toBeInTheDocument();
    expect(screen.queryByText('Configuration updated')).not.toBeInTheDocument();
});

it('sends a suggested question and hides the suggestions', () => {
    render(preview());
    const sent = vi.fn();
    store.getState().eventTarget.addEventListener('userResendMsgEvent', event => sent((event as CustomEvent).detail));
    fireEvent.click(screen.getByText('Top products?'));
    expect(sent).toHaveBeenCalledWith({ send: true, message: 'Top products?' });
    expect(screen.queryByText('Top products?')).not.toBeInTheDocument();
});

it('keeps the composer and its draft when the first message replaces the opening, and after clearing (AC-13)', () => {
    render(preview());
    const composer = screen.getByRole('textbox', { name: 'composer' });
    fireEvent.change(composer, { target: { value: 'draft' } });
    rows([guide, question]);
    expect(screen.queryByRole('heading', { name: 'Sales' })).not.toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'composer' })).toBe(composer);
    expect(composer).toHaveValue('draft');
    rows([]);
    expect(screen.getByRole('heading', { name: 'Sales' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'composer' })).toBe(composer);
});

it('folds a round of thinking and tool calls into one row and leaves the answer below (AC-12)', () => {
    render(preview());
    rows([guide, question,
        { id: '2', category: 'reasoning_answer', is_bot: true, end: true, message: 'First thought' },
        { id: '3', category: 'tool', is_bot: true, end: true, message: { tool_key: 'get_time', output: '12:00' } },
        { id: '4', category: 'answer', is_bot: true, end: true, message: 'It is noon' }]);
    expect(screen.getAllByTestId('app-chat-process')).toHaveLength(1);
    expect(screen.getByText('It is noon')).toBeInTheDocument();
});

it('shows a round as running only while it runs, not when the conversation is locked by an error', () => {
    act(() => store.getState().setInputLocked(true, true));
    expect(store.getState().roundRunning).toBe(true);
    act(() => store.getState().setInputLocked(true));
    expect(store.getState()).toMatchObject({ inputLocked: true, roundRunning: false });
});
