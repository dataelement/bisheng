import { StrictMode, useCallback, useEffect, useLayoutEffect, useState, useSyncExternalStore } from 'react';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { parkChatAsk, useChatAskHandoff, type ChatAsk } from './chatAskHandoff';
import { useChatModelResolution, readConversationModel } from '~/hooks/useChatModelResolution';
import modelState from '~/store/modeltype';
import { useConversationKnowledge } from '~/hooks/useConversationKnowledge';
import { ArticleAskBar } from '~/pages/Subscription/AiChat/ArticleAskBar';

const { RecoilRoot, useRecoilState } = jest.requireActual<typeof import('recoil')>('recoil');

let mockActivate: () => void;
jest.mock('react-activation', () => ({ useActivate: (callback: () => void) => { mockActivate = callback; } }));
jest.mock('react-router-dom', () => ({ useNavigate: () => jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useNewConvo: () => ({ newConversation: jest.fn() }) }));
jest.mock('~/pages/Subscription/AiChat/ArticleDockInput', () => ({
  DockInput: ({ onSend }: { onSend: (text: string) => void }) => <button onClick={() => onSend('Summary')}>Ask</button>,
}));
const models = [{ id: 1, name: 'Alpha' }, { id: 2, name: 'Beta' }];
const send = jest.fn<boolean, [unknown]>(() => true);
const rejected = jest.fn();
type Kb = { id: string; name: string; type: string };

function useLanding({ cid = 'new', ready = true, catalog = models, task = false } = {}) {
  const [mode, setMode] = useState<'daily' | 'task'>(task ? 'task' : 'daily');
  const [model, setModel] = useState({ id: 1 });
  const [kbs, setKbs] = useState<Kb[]>([{ id: 'old-space', name: 'Old', type: 'space' }]);
  const { persistPick } = useChatModelResolution({
    userId: 'tester', conversationId: cid, mode, models: catalog, adminDefaultId: '1', ready,
    onResolved: (value) => setModel({ id: Number(value.id) }),
  });
  useEffect(() => {
    if (ready) setKbs([{ id: 'saved-space', name: 'Saved', type: 'space' }]);
  }, [ready]);
  const selectModel = useCallback((id: number, scope: 'draft') => {
    if (!catalog.some((option) => option.id === id)) return false;
    persistPick(id, scope);
    setModel({ id });
    return true;
  }, [catalog, persistPick]);
  const sendMessage = useCallback((text: string) => send({ text, model: model.id, kbs, mode }), [model, kbs, mode]);
  const onTake = useCallback(() => setMode('daily'), []);
  return useChatAskHandoff({
    conversationId: cid, activeConversationId: cid, locationKey: cid, selectedKbs: kbs, setSelectedKbs: setKbs,
    sendMessage, ready: ready && mode === 'daily', selectedModelId: model.id,
    selectModel, onModelUnavailable: rejected, onTake,
  });
}
const question: ChatAsk = { text: 'Count entries', modelId: 2, space: { id: 'space-1', name: 'Knowledge' } };
beforeEach(() => localStorage.clear());

test('selects the conversation layout on the first render while the fresh chat and config are pending', () => {
  const commits: boolean[] = [];
  const sendMessage = jest.fn(() => true);
  parkChatAsk(question);
  const { result, rerender, unmount } = renderHook(({ activeId }) => {
    const [selectedKbs, setSelectedKbs] = useState<Kb[]>([]);
    const handoff = useChatAskHandoff({
      conversationId: 'new', activeConversationId: activeId, locationKey: 'landing',
      selectedKbs, setSelectedKbs, sendMessage, ready: false,
      selectedModelId: 1, selectModel: () => true, onModelUnavailable: rejected,
    });
    useLayoutEffect(() => { commits.push(handoff.isTextAskPending); });
    return handoff;
  }, { initialProps: { activeId: 'previous' } });
  expect(commits).toEqual([true]);
  expect(result.current.isTextAskPending).toBe(true);
  expect(sendMessage).not.toHaveBeenCalled();
  rerender({ activeId: 'new' });
  expect(commits.every(Boolean)).toBe(true);
  expect(sendMessage).not.toHaveBeenCalled();
  unmount();
});

test('keeps the conversation layout through preparation and async send, then allows an ordinary new chat', async () => {
  let accept: (value: boolean) => void = () => undefined;
  const sendMessage = jest.fn(() => new Promise<boolean>((resolve) => { accept = resolve; }));
  const selectModel = jest.fn(() => true);
  const commits: boolean[] = [];
  parkChatAsk({ ...question, modelId: 1 });
  const { result, rerender } = renderHook(({ ready }) => {
    const [selectedKbs, setSelectedKbs] = useState<Kb[]>([]);
    const handoff = useChatAskHandoff({
      conversationId: 'new', activeConversationId: 'new', locationKey: 'landing',
      selectedKbs, setSelectedKbs, sendMessage, ready,
      selectedModelId: 1, selectModel, onModelUnavailable: rejected,
    });
    useLayoutEffect(() => { commits.push(handoff.isTextAskPending); });
    return handoff;
  }, { initialProps: { ready: false } });
  expect(result.current.isTextAskPending).toBe(true);
  rerender({ ready: true });
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(result.current.isTextAskPending).toBe(true);
  expect(commits.every(Boolean)).toBe(true);
  await act(async () => { accept(true); });
  expect(result.current.isTextAskPending).toBe(false);
  expect(sendMessage).toHaveBeenCalledTimes(1);
});

test('a cached task conversation waits for the fresh daily chat and sends once with the chosen model and space', () => {
  parkChatAsk(question);
  const view = renderHook(useLanding, { initialProps: { cid: 'old-conversation', ready: false, catalog: models, task: true }, wrapper: StrictMode });
  expect(send).toHaveBeenCalledTimes(0);
  view.rerender({ cid: 'new', ready: false, catalog: models, task: true });
  act(() => mockActivate());
  expect(send).toHaveBeenCalledTimes(0);
  view.rerender({ cid: 'new', ready: true, catalog: models, task: true });
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith({ text: 'Count entries', model: 2, kbs: [{ id: 'space-1', name: 'Knowledge', type: 'space' }], mode: 'daily' });
  expect(readConversationModel('tester', 'daily', 'new')).toBe('2');
  act(() => mockActivate());
  expect(send).toHaveBeenCalledTimes(1);
});

test('the same model still gets persisted for the new conversation', () => {
  parkChatAsk({ ...question, modelId: 1 });
  renderHook(useLanding);
  expect(send).toHaveBeenCalledTimes(1);
  expect(readConversationModel('tester', 'daily', 'new')).toBe('1');
});

test.each([1, 2])('a knowledge ask settles once with shared model %s and survives consecutive asks', (modelId) => {
  parkChatAsk({ ...question, modelId });
  const select = jest.fn();
  const view = renderHook(() => {
    const [model, setModel] = useRecoilState(modelState.chatModel);
    const { selectedOrgKbs, setSelectedOrgKbs } = useConversationKnowledge('tester', 'new');
    const { persistPick } = useChatModelResolution({
      userId: 'tester', conversationId: 'new', mode: 'daily', models, adminDefaultId: '1', ready: true,
      onResolved: (value) => setModel({ id: Number(value.id), name: value.name || '' }),
    });
    const selectModel = useCallback((id: number) => {
      select(id);
      persistPick(id);
      setModel({ id, name: 'Beta', manual: true, mode: 'daily' });
      return true;
    }, [persistPick, setModel]);
    const sendMessage = useCallback((text: string) => send({ text, model: model.id, kbs: selectedOrgKbs }), [model, selectedOrgKbs]);
    useChatAskHandoff({
      conversationId: 'new', activeConversationId: 'new', locationKey: 'landing', selectedKbs: selectedOrgKbs,
      setSelectedKbs: setSelectedOrgKbs, sendMessage, ready: true, selectedModelId: model.id,
      selectModel, onModelUnavailable: rejected,
    });
  }, { wrapper: ({ children }) => <StrictMode><RecoilRoot>{children}</RecoilRoot></StrictMode> });
  expect(select).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith({ text: 'Count entries', model: modelId, kbs: [{ id: 'space-1', name: 'Knowledge', type: 'space' }] });
  parkChatAsk({ ...question, text: 'Another question', modelId });
  act(() => mockActivate());
  expect(select).toHaveBeenCalledTimes(2);
  expect(send).toHaveBeenCalledTimes(2);
  expect(send).toHaveBeenLastCalledWith({ text: 'Another question', model: modelId, kbs: [{ id: 'space-1', name: 'Knowledge', type: 'space' }] });
  act(() => mockActivate());
  expect(send).toHaveBeenCalledTimes(2);
  view.unmount();
});

test('an unavailable model returns the question for editing and requires a fresh pick', () => {
  parkChatAsk({ ...question, modelId: 99 });
  const { result } = renderHook(useLanding);
  expect(result.current.isTextAskPending).toBe(false);
  expect(send).toHaveBeenCalledTimes(0);
  expect(rejected).toHaveBeenCalledWith({ ...question, modelId: 99 });
});

test('a withdrawal while switching models returns the question instead of waiting indefinitely', () => {
  parkChatAsk(question);
  const { result, rerender } = renderHook(({ catalog }) => {
    const [selectedKbs, setSelectedKbs] = useState<Kb[]>([]);
    return useChatAskHandoff({
      conversationId: 'new', activeConversationId: 'new', locationKey: 'landing',
      selectedKbs, setSelectedKbs, sendMessage: send, models: catalog, ready: true,
      selectedModelId: 1, selectModel: () => true, onModelUnavailable: rejected,
    });
  }, { initialProps: { catalog: models } });
  expect(result.current.isTextAskPending).toBe(true);
  rerender({ catalog: [models[0]] });
  expect(result.current.isTextAskPending).toBe(false);
  expect(rejected).toHaveBeenCalledWith(question);
  expect(send).not.toHaveBeenCalled();
});

test('the article bar hands its selected model to the composer along with the file', () => {
  localStorage.setItem('bs:tester:chatModel', '1');
  render(<ArticleAskBar article={{ title: 'Article', content: 'Body' } as never}
    model={{ value: 2, options: models as never, onChange: jest.fn() }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
  const { result } = renderHook(useLanding);
  expect(result.current.attachmentAsk).toMatchObject({ text: 'Summary', modelId: 2, file: expect.any(File) });
  expect(readConversationModel('tester', 'daily', 'new')).toBe('2');
  expect(localStorage.getItem('bs:tester:chatModel')).toBe('1');
  expect(send).not.toHaveBeenCalled();
});

test('an unavailable article model returns both the text and file for manual sending', () => {
  const file = new File(['Article'], 'article.md');
  const ask = { text: 'Summarize', attachment: file, modelId: 99 };
  parkChatAsk(ask);
  const { result } = renderHook(useLanding);
  expect(rejected).toHaveBeenCalledWith(ask);
  expect(result.current.attachmentAsk?.file).toBe(file);
  expect(result.current.attachmentAsk).toMatchObject({ modelId: 99, text: ask.text, manualOnly: true });
  expect(send).not.toHaveBeenCalled();
});

test('an article waiting for permission never uploads in the next draft', () => {
  parkChatAsk({ text: 'Unsent', attachment: new File(['Article'], 'article.md'), modelId: 2 });
  const { result, rerender } = renderHook(({ draft }) => useChatAskHandoff({
    conversationId: 'new', activeConversationId: 'new', locationKey: draft, draftIdentity: draft,
    selectedKbs: [], setSelectedKbs: jest.fn(), sendMessage: send,
    ready: true, selectedModelId: 1, selectModel: () => false, onModelUnavailable: rejected,
  }), { initialProps: { draft: 'original' } });
  expect(result.current.attachmentAsk?.manualOnly).toBe(true);
  rerender({ draft: 'next' });
  expect(result.current.attachmentAsk).toBeNull();
  expect(send).not.toHaveBeenCalled();
});

test('an article attachment is released once after the old knowledge selection clears', () => {
  const file = new File(['Article'], 'article.md');
  parkChatAsk({ text: 'Summarize', attachment: file });
  const { result } = renderHook(useLanding);
  expect(send).toHaveBeenCalledTimes(0);
  expect(result.current.attachmentAsk).toEqual({ key: expect.any(String), text: 'Summarize', file });
  expect(result.current.isTextAskPending).toBe(false);
  act(() => result.current.retireAttachmentAsk());
  act(() => mockActivate());
  expect(result.current.attachmentAsk).toBeNull();
});

const space = { id: '101', name: 'K1' };
const selection = [{ ...space, type: 'space' }];
const spaceReferences = { composerReferences: [{ kind: 'space', label: space.name, offset: 0 }] };
const strictWrapper = StrictMode;

function renderHandoff(activeConversationId = 'new') {
  const sendMessage = jest.fn(() => true);
  const onTake = jest.fn();
  const hook = renderHook(({ activeId, locationKey, send }) => {
    const [selectedKbs, setSelectedKbs] = useState(selection);
    return {
      ...useChatAskHandoff({
        conversationId: 'new', activeConversationId: activeId, locationKey,
        selectedKbs, setSelectedKbs, sendMessage: send, onTake,
        ready: true, selectedModelId: 1, selectModel: jest.fn(() => true), onModelUnavailable: rejected,
      }),
      selectedKbs,
    };
  }, { initialProps: { activeId: activeConversationId, locationKey: 'landing', send: sendMessage },
    wrapper: strictWrapper });
  return { ...hook, sendMessage, onTake };
}

test('waits for the sending conversation to reach the new route', () => {
  parkChatAsk({ text: 'question', space });
  const { rerender, sendMessage, onTake } = renderHandoff('previous-chat');
  expect(onTake).toHaveBeenCalledTimes(0);
  expect(sendMessage).toHaveBeenCalledTimes(0);
  rerender({ activeId: 'new', locationKey: 'landing', send: sendMessage });
  expect(onTake).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledWith('question', null, spaceReferences);
});

test('keeps a rejected ask until a ready sender accepts it', async () => {
  const { rerender, sendMessage } = renderHandoff();
  sendMessage.mockReturnValue(false);
  parkChatAsk({ text: 'question', space });
  await act(async () => mockActivate());
  expect(sendMessage).toHaveBeenCalledWith('question', null, spaceReferences);
  const readySend = jest.fn(() => true);
  rerender({ activeId: 'new', locationKey: 'landing', send: readySend });
  expect(readySend).toHaveBeenCalledTimes(1);
  act(() => { mockActivate(); mockActivate(); });
  expect(readySend).toHaveBeenCalledTimes(1);
});

test('activation picks up consecutive asks with the same location and selection', () => {
  const { sendMessage } = renderHandoff();
  for (const text of ['first', 'second', 'third']) {
    parkChatAsk({ text, space });
    act(() => mockActivate());
    act(() => mockActivate());
  }
  expect(sendMessage.mock.calls).toEqual(['first', 'second', 'third'].map(text => [text, null, spaceReferences]));
});

test('strict effect replay submits a mounted ask exactly once', () => {
  parkChatAsk({ text: 'question', space });
  const { sendMessage } = renderHandoff();
  expect(sendMessage).toHaveBeenCalledTimes(1);
});

test('stages a plain question and retires it on acceptance', () => {
  parkChatAsk({ text: 'plain question' });
  const { sendMessage } = renderHandoff();
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledWith('plain question');
});

test('hands consecutive article uploads to the input after the fresh chat is ready', () => {
  const file = new File(['article'], 'article.md', { type: 'text/markdown' });
  parkChatAsk({ text: 'first article question', attachment: file });
  const { result, rerender, sendMessage } = renderHandoff('previous-chat');
  expect(result.current.attachmentAsk).toBeNull();
  rerender({ activeId: 'new', locationKey: 'landing', send: sendMessage });
  const firstKey = result.current.attachmentAsk?.key;
  expect(result.current.selectedKbs).toEqual([]);
  expect(result.current.attachmentAsk?.text).toBe('first article question');
  expect(result.current.attachmentAsk?.file).toBe(file);
  act(() => result.current.retireAttachmentAsk());
  parkChatAsk({ text: 'second article question', attachment: file });
  act(() => mockActivate());
  expect(result.current.attachmentAsk?.text).toBe('second article question');
  expect(result.current.attachmentAsk?.file).toBe(file);
  expect(result.current.attachmentAsk?.key).not.toBe(firstKey);
  expect(sendMessage).toHaveBeenCalledTimes(0);
});

// Idempotent selection setters are valid: preparing an ask must advance even
// when the model and knowledge scope already match the requested values.
test.each([
  { text: 'same model and space', modelId: 1, space },
  { text: 'same space', space },
  { text: 'empty scope' },
  { text: 'article', attachment: new File(['article'], 'article.md') },
])('advances preparation with unchanged selections: $text', (ask) => {
  const sendMessage = jest.fn(() => true);
  const setSelectedKbs = jest.fn();
  const selectModel = jest.fn(() => true);
  parkChatAsk(ask);
  const { result } = renderHook(() => useChatAskHandoff({
    conversationId: 'new', activeConversationId: 'new', locationKey: 'landing',
    selectedKbs: 'space' in ask ? selection : [], setSelectedKbs, sendMessage,
    ready: true, selectedModelId: 1, selectModel, onModelUnavailable: rejected,
  }), { wrapper: StrictMode });
  if ('attachment' in ask) {
    expect(result.current.attachmentAsk).toEqual({ key: expect.any(String), text: ask.text, file: ask.attachment });
    expect(sendMessage).toHaveBeenCalledTimes(0);
  } else {
    expect(sendMessage).toHaveBeenCalledTimes(1);
    if (ask.space) expect(sendMessage).toHaveBeenCalledWith(ask.text, null, spaceReferences);
    else expect(sendMessage).toHaveBeenCalledWith(ask.text);
  }
  act(() => { mockActivate(); mockActivate(); });
  expect(sendMessage).toHaveBeenCalledTimes('attachment' in ask ? 0 : 1);
});

// The production model atom notifies subscribers synchronously. The composer
// also publishes selection presence during layout, which flushes passive effects.
test.each([1, 2])('prepares once when a synchronous model store publishes model %s during layout', (modelId) => {
  let model = { id: 1 };
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => { listeners.delete(listener); };
  };
  const readModel = () => model;
  const selectModel = jest.fn((id: number) => {
    model = { id };
    listeners.forEach((listener) => listener());
    return true;
  });
  const sendMessage = jest.fn<boolean, [string]>(() => true);
  const asks = [
    { text: 'first question', modelId, space: { id: '11', name: 'First space' } },
    { text: 'second question', modelId, space: { id: '12', name: 'Second space' } },
  ];
  function SelectionPresence({ selected, onChange }: { selected: boolean; onChange: (value: boolean) => void }) {
    useLayoutEffect(() => { onChange(selected); }, [selected, onChange]);
    return null;
  }
  function SynchronousLanding() {
    const selectedModel = useSyncExternalStore(subscribe, readModel);
    const [kbs, setKbs] = useState<Kb[]>([]);
    const [, setHasSelection] = useState(false);
    useChatAskHandoff({
      conversationId: 'new', activeConversationId: 'new', locationKey: 'landing',
      selectedKbs: kbs, setSelectedKbs: setKbs, selectedModelId: selectedModel.id,
      selectModel, sendMessage: (text) => {
        expect(selectedModel.id).toBe(modelId);
        expect(kbs).toEqual([{ ...asks[sendMessage.mock.calls.length].space, type: 'space' }]);
        return sendMessage(text);
      },
      ready: true, onModelUnavailable: rejected,
    });
    return <SelectionPresence selected={kbs.length > 0} onChange={setHasSelection} />;
  }
  parkChatAsk(asks[0]);
  render(<StrictMode><SynchronousLanding /></StrictMode>);
  expect(selectModel).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledTimes(1);
  parkChatAsk(asks[1]);
  act(() => mockActivate());
  expect(selectModel).toHaveBeenCalledTimes(2);
  expect(sendMessage).toHaveBeenCalledTimes(2);
});

test('hands the selected tag to its own space before sending', () => {
  const tag = { id: 7, name: 'Report' };
  parkChatAsk({ text: 'tagged question', space: { ...space, tag } });
  const { result, sendMessage } = renderHandoff();
  expect(result.current.selectedKbs).toEqual([{ ...space, type: 'space', tag }]);
  expect(sendMessage).toHaveBeenCalledTimes(1);
  expect(sendMessage).toHaveBeenCalledWith('tagged question', null, {
    composerReferences: [
      ...spaceReferences.composerReferences,
      { kind: 'space', label: '#Report', offset: 0, is_tag: true },
    ],
  });
});
