/** @jest-environment jsdom */
import { renderHook } from '@testing-library/react';
import {
  resendConversationActivity,
  resetDesktopConversationBridge,
  useDesktopConversationActivity,
  useDesktopConversationRenamed,
  reportProjectConversationCreated,
} from './desktopConversationBridge';

let mockChannel = 'desktop';
let mockHostHeader = false;
jest.mock('~/utils/clientEnvironment', () => {
  const actual = jest.requireActual('~/utils/clientEnvironment');
  // React snapshots must stay stable between reads, so reuse one object per channel.
  const snapshots = new Map();
  const getClientEnvironment = () => {
    const base = actual.getClientEnvironment();
    const stamp = `${mockChannel}:${mockHostHeader}`;
    const cached = snapshots.get(stamp);
    if (cached?.base === base) return cached.value;
    const value = {
      ...base,
      channel: mockChannel,
      capabilities: { ...base.capabilities, hasHostChatHeader: mockHostHeader },
    };
    snapshots.set(stamp, { base, value });
    return value;
  };
  return { ...actual, getClientEnvironment };
});

beforeEach(() => {
  resetDesktopConversationBridge();
  mockChannel = 'desktop';
  mockHostHeader = false;
});
afterEach(() => {
  delete window.dshChatPresentation;
});

it('reports committed project creation to the native sidebar and tolerates older hosts', () => {
  const report = jest.fn();
  window.dshChatPresentation = { reportProjectConversationCreated: report };
  reportProjectConversationCreated('chat-one', 'project-one');
  expect(report).toHaveBeenCalledWith({ conversationId: 'chat-one', projectId: 'project-one' });
  reportProjectConversationCreated('new', 'project-one');
  expect(report).toHaveBeenCalledTimes(1);
  mockChannel = 'web';
  reportProjectConversationCreated('chat-two', 'project-one');
  expect(report).toHaveBeenCalledTimes(1);
  mockChannel = 'desktop';
  delete window.dshChatPresentation;
  expect(() => reportProjectConversationCreated('chat-three', 'project-one')).not.toThrow();
});

describe('useDesktopConversationActivity', () => {
  it('reports the union of every chat instance once per change and releases on unmount', () => {
    const reportRunning = jest.fn();
    window.dshChatPresentation = { reportLanding: jest.fn(), reportRunning };
    const first = renderHook(({ ids }) => useDesktopConversationActivity('owner-a', ids), {
      initialProps: { ids: ['chat-a'] },
    });
    const second = renderHook(() => useDesktopConversationActivity('owner-b', ['chat-b', 'chat-a']));
    expect(reportRunning.mock.calls).toEqual([[['chat-a']], [['chat-a', 'chat-b']]]);
    // A re-render with the same running set stays quiet.
    first.rerender({ ids: ['chat-a', 'chat-a'] });
    expect(reportRunning).toHaveBeenCalledTimes(2);
    second.unmount();
    expect(reportRunning).toHaveBeenLastCalledWith(['chat-a']);
    first.rerender({ ids: [] });
    expect(reportRunning).toHaveBeenLastCalledWith([]);
    expect(reportRunning).toHaveBeenCalledTimes(4);
  });

  it('reports to a mobile host that owns the chat header', () => {
    mockChannel = 'web';
    mockHostHeader = true;
    const reportRunning = jest.fn();
    window.dshChatPresentation = { reportLanding: jest.fn(), reportRunning };
    renderHook(() => useDesktopConversationActivity('owner-a', ['chat-a']));
    expect(reportRunning).toHaveBeenLastCalledWith(['chat-a']);
  });

  it('stays silent outside the desktop and tolerates hosts without activity support', () => {
    mockChannel = 'web';
    mockHostHeader = false;
    const reportRunning = jest.fn();
    window.dshChatPresentation = { reportLanding: jest.fn(), reportRunning };
    renderHook(() => useDesktopConversationActivity('owner-a', ['chat-a']));
    resendConversationActivity();
    expect(reportRunning).not.toHaveBeenCalled();
    mockChannel = 'desktop';
    window.dshChatPresentation = { reportLanding: jest.fn() };
    expect(() => renderHook(() => useDesktopConversationActivity('owner-b', ['chat-b']))).not.toThrow();
  });

  it('re-sends the current list after navigation, but only once something was reported', () => {
    const reportRunning = jest.fn();
    window.dshChatPresentation = { reportLanding: jest.fn(), reportRunning };
    resendConversationActivity();
    expect(reportRunning).not.toHaveBeenCalled();
    renderHook(() => useDesktopConversationActivity('owner-a', ['chat-a']));
    resendConversationActivity();
    expect(reportRunning.mock.calls).toEqual([[['chat-a']], [['chat-a']]]);
  });
});

describe('useDesktopConversationRenamed', () => {
  it('subscribes once, calls the latest handler and unsubscribes on unmount', () => {
    let listener: ((conversationId: string) => void) | undefined;
    const unsubscribe = jest.fn();
    const onConversationRenamed = jest.fn((next: (conversationId: string) => void) => { listener = next; return unsubscribe; });
    window.dshChatPresentation = { reportLanding: jest.fn(), onConversationRenamed };
    const first = jest.fn();
    const latest = jest.fn();
    const { rerender, unmount } = renderHook(({ handler }) => useDesktopConversationRenamed(handler), { initialProps: { handler: first } });
    rerender({ handler: latest });
    listener?.('chat-a');
    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledWith('chat-a');
    expect(onConversationRenamed).toHaveBeenCalledTimes(1);
    unmount();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
  });

  it('does nothing outside the desktop or on hosts without rename support', () => {
    mockChannel = 'web';
    const onConversationRenamed = jest.fn(() => () => {});
    window.dshChatPresentation = { reportLanding: jest.fn(), onConversationRenamed };
    renderHook(() => useDesktopConversationRenamed(jest.fn()));
    expect(onConversationRenamed).not.toHaveBeenCalled();
    mockChannel = 'desktop';
    window.dshChatPresentation = { reportLanding: jest.fn() };
    expect(() => renderHook(() => useDesktopConversationRenamed(jest.fn()))).not.toThrow();
  });
});
