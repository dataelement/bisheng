import { act, renderHook } from '@testing-library/react';
// eslint-disable-next-line no-restricted-imports -- Verify the existing conversation atoms without adding state.
import { RecoilRoot, useRecoilValue, useSetRecoilState } from 'recoil';
import type { ReactNode } from 'react';
import { chatIdState, chatsState, submitDataState } from './store/atoms';
import { useAreaText } from './useAreaText';

jest.mock('.', () => ({ FLOW_TYPES: { WORK_FLOW: 10, ASSISTANT: 5, SKILL: 1 } }));
jest.mock('./useWebsocket', () => ({ ActionType: { INPUT: 'input', SKILL_INPUT: 'skill_input' } }));
jest.mock('~/api/request', () => ({ showApiError: jest.fn() }));

function open() {
    const getContext = jest.fn().mockResolvedValue({ context_id: 'issued-context', expires_at: '' });
    const wrapper = ({ children }: { children: ReactNode }) => <RecoilRoot initializeState={({ set }) => {
        set(chatIdState, 'chat-1');
        const chat = { flow: { id: 'assistant-1', flow_type: 5, isNew: true }, messages: [] };
        set(chatsState, { 'chat-1': chat, 'chat-2': chat } as never);
    }}>{children}</RecoilRoot>;
    const hook = renderHook(() => {
        const composer = useAreaText(getContext);
        const submitted = useRecoilValue(submitDataState);
        return { ...composer, submitted, changeChat: useSetRecoilState(chatIdState) };
    }, { wrapper });
    return { ...hook, getContext };
}

it('sends the issued context even after an uploaded attachment has been removed', async () => {
    const { result, getContext } = open();
    await act(async () => { await result.current.handleSendClick('hello'); });
    expect(getContext).toHaveBeenCalledTimes(1);
    expect(result.current.submitted).toMatchObject({ data: { inputs: { input: 'hello', context_id: 'issued-context', files: [] } } });
});

it('AC-19/21 never sends an attachment from a previous assistant chat', async () => {
    const { result } = open();
    act(() => result.current.setChatFiles([{ file_id: 'first', file_name: 'cup.png' }] as never));
    act(() => result.current.changeChat('chat-2'));
    await act(async () => { await result.current.handleSendClick('new task'); });
    expect(result.current.submitted).toMatchObject({ data: { inputs: { files: [] } } });
});

it('AC-19 blocks guide questions during an incomplete upload, even with a previously valid image', async () => {
    const { result, getContext } = open();
    act(() => result.current.setChatFiles([{ file_id: 'first', file_name: 'cup.png' }] as never));
    act(() => result.current.setChatFiles(null));
    await act(async () => { await result.current.handleSendClick('create poster'); });
    expect(getContext).not.toHaveBeenCalled();
    expect(result.current.submitted).toBeNull();
});

it('keeps original file identity, hash and warning in the actual assistant send payload', async () => {
    const { result } = open();
    act(() => result.current.setChatFiles([{ file_id: 'original', file_name: 'source.docx', filepath: '/api/v1/assistant/runtime/files/original', content_hash: 'hash', warning: 'format warning' }] as never));
    await act(async () => { await result.current.handleSendClick('read original'); });
    expect(result.current.submitted).toMatchObject({ data: { inputs: { context_id: 'issued-context', files: [{ file_id: 'original', file_name: 'source.docx', content_hash: 'hash', warning: 'format warning' }] } } });
});
