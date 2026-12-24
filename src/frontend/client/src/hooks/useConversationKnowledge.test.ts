import { act, renderHook } from '@testing-library/react';
import { RESTORED_KNOWLEDGE, useConversationKnowledge } from './useConversationKnowledge';

const k1 = [{ id: '101', name: 'K1', type: 'space' }];
const k2 = [{ id: '202', name: 'K2', type: 'space' }];
const defaults = [{ id: '303', name: 'Default', type: 'space' }];
beforeEach(() => localStorage.clear());

it('isolates accounts and restores saved selections across remounts', () => {
  const { result, rerender, unmount } = renderHook(({ user }) => useConversationKnowledge(user, 'c1'), {
    initialProps: { user: 'u1' },
  });
  act(() => result.current.setSelectedOrgKbs(k1));
  rerender({ user: 'u2' });
  expect(result.current.selectedOrgKbs).toEqual([]);
  act(() => result.current.setSelectedOrgKbs(k2));
  rerender({ user: 'u1' });
  expect(result.current.selectedOrgKbs).toEqual(k1);
  unmount();
  const restored = renderHook(() => useConversationKnowledge('u2', 'c1')).result.current.selectedOrgKbs;
  expect(restored).toEqual([{ ...k2[0], [RESTORED_KNOWLEDGE]: 'bs-conversation:u2:knowledge:c1' }]);
});

it('applies defaults to new chats and preserves explicit clears', () => {
  const chat = renderHook(({ cid }) => useConversationKnowledge('u1', cid, defaults), {
    initialProps: { cid: 'new' },
  });
  expect(chat.result.current.selectedOrgKbs).toEqual(defaults);
  act(() => chat.result.current.setSelectedOrgKbs([]));
  chat.rerender({ cid: 'c1' });
  expect(chat.result.current.selectedOrgKbs).toEqual([]);
  chat.rerender({ cid: 'new' });
  expect(chat.result.current.selectedOrgKbs).toEqual([]);
});

it('keeps a newer draft when a previous first turn receives its server id', () => {
  const chat = renderHook(() => useConversationKnowledge('u1', 'new'));
  act(() => chat.result.current.setSelectedOrgKbs(k1));
  const snapshot = chat.result.current.selectedOrgKbs;
  act(() => chat.result.current.setSelectedOrgKbs(k2));
  act(() => chat.result.current.promoteSelection('new', 'c1', snapshot));
  expect(chat.result.current.selectedOrgKbs).toEqual(k2);
  expect(JSON.parse(localStorage.getItem('bs-conversation:u1:knowledge:c1')!)).toEqual(k1);
});

it('clears a restored draft when its selection is promoted to the new conversation', () => {
  localStorage.setItem('bs-conversation:u1:knowledge:new:chat', JSON.stringify(k1));
  const chat = renderHook(({ cid }) => useConversationKnowledge('u1', cid, defaults), {
    initialProps: { cid: 'new' },
  });
  const snapshot = chat.result.current.selectedOrgKbs;
  act(() => chat.result.current.promoteSelection('new', 'c1', snapshot));
  expect(chat.result.current.selectedOrgKbs).toEqual(defaults);
  chat.rerender({ cid: 'c1' });
  expect(chat.result.current.selectedOrgKbs).toEqual(snapshot);
  expect(chat.result.current.restoredKnowledge).toEqual([]);
});

it('binds retained callbacks to their original conversation', () => {
  const chat = renderHook(({ cid }) => useConversationKnowledge('u1', cid), { initialProps: { cid: 'c1' } });
  const updateC1 = chat.result.current.setSelectedOrgKbs;
  chat.rerender({ cid: 'c2' });
  act(() => chat.result.current.setSelectedOrgKbs(k2));
  act(() => updateC1(k1));
  expect(chat.result.current.selectedOrgKbs).toEqual(k2);
  chat.rerender({ cid: 'c1' });
  expect(chat.result.current.selectedOrgKbs).toEqual(k1);
});

it('keeps main-chat and subscription drafts separate', () => {
  const main = renderHook(() => useConversationKnowledge('u1', 'new'));
  act(() => main.result.current.setSelectedOrgKbs(k1));
  const dock = renderHook(() => useConversationKnowledge('u1', 'new', [], 'subscription'));
  expect(dock.result.current.selectedOrgKbs).toEqual([]);
  act(() => dock.result.current.setSelectedOrgKbs(k2));
  expect(main.result.current.selectedOrgKbs).toEqual(k1);
});

it('reads a saved legacy organization selection as knowledge spaces, one per id', () => {
  localStorage.setItem('bs-conversation:u1:knowledge:c1', JSON.stringify([
    { id: '303', name: 'Legacy', type: 'org' },
    { id: '303', name: 'Legacy', type: 'space' },
    ...k1,
  ]));
  const chat = renderHook(() => useConversationKnowledge('u1', 'c1'));
  expect(chat.result.current.selectedOrgKbs.map(({ id, name, type }) => ({ id, name, type })))
    .toEqual([{ id: '303', name: 'Legacy', type: 'space' }, ...k1]);
});

it('retains mounted selections when persistent storage is unavailable', () => {
  jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked'); });
  jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('blocked'); });
  const chat = renderHook(({ cid }) => useConversationKnowledge('u1', cid), { initialProps: { cid: 'c1' } });
  act(() => chat.result.current.setSelectedOrgKbs(k1));
  chat.rerender({ cid: 'c2' });
  act(() => chat.result.current.setSelectedOrgKbs(k2));
  chat.rerender({ cid: 'c1' });
  expect(chat.result.current.selectedOrgKbs).toEqual(k1);
});
