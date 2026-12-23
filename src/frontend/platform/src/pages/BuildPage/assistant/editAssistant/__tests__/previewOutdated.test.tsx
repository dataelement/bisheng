import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import TestChat from '../TestChat';

vi.mock('@bisheng/chat', () => ({ useRuntimeContext: () => vi.fn() }));
vi.mock('@/controllers/API/assistantRuntime', () => ({ createAssistantRuntimeContext: vi.fn(), touchAssistantRuntimeContext: vi.fn(), closeAssistantRuntimeContext: vi.fn(), uploadAssistantRuntimeFile: vi.fn() }));
vi.mock('@/components/bs-comp/chatComponent/messageStore', () => ({ useMessageStore: () => ({ messages: [], changeChatId: vi.fn(), inputLocked: false }) }));
vi.mock('@/components/bs-comp/cardComponent/avatar', () => ({ default: () => null }));
vi.mock('@/components/bs-comp/chatComponent', () => ({
    default: ({ composerNotice, composerGuard }: { composerNotice: ReactNode; composerGuard?: object }) =>
        <div {...composerGuard}>{composerNotice}<button>stop</button><textarea aria-label="composer" /></div>,
}));
afterEach(cleanup);

const show = (outdated: boolean, online = false) => {
    vi.stubGlobal('localStorage', { getItem: () => '' });
    const onApply = vi.fn();
    render(<TestChat assisId="a" guideQuestion={[]} onClear={vi.fn()} outdated={outdated} online={online} onApply={onApply} />);
    return onApply;
};

it('AC-04: reaching for the composer saves first, by pointer or by keyboard', () => {
    const onApply = show(true);
    expect(screen.getByRole('status')).toHaveTextContent('build.previewOutdated');
    fireEvent.pointerDown(screen.getByLabelText('composer'));
    expect(onApply).toHaveBeenCalledTimes(1);
    fireEvent.focus(screen.getByLabelText('composer'));
    expect(onApply).toHaveBeenCalledTimes(2);
});

it('AC-04: the notice button saves once, on click only', () => {
    const onApply = show(true);
    const button = screen.getByRole('button', { name: 'build.saveAndRestart' });
    fireEvent.pointerDown(button);
    fireEvent.focus(button);
    expect(onApply).not.toHaveBeenCalled();
    fireEvent.click(button);
    expect(onApply).toHaveBeenCalledTimes(1);
});

it('AC-04: an up-to-date preview neither warns nor saves', () => {
    const onApply = show(false);
    expect(screen.queryByRole('status')).toBeNull();
    fireEvent.pointerDown(screen.getByLabelText('composer'));
    expect(onApply).not.toHaveBeenCalled();
});

it('leaves the other composer controls alone while changes are unsaved', () => {
    const onApply = show(true);
    fireEvent.pointerDown(screen.getByRole('button', { name: 'stop' }));
    expect(onApply).not.toHaveBeenCalled();
});

it('an online assistant cannot be saved, so the preview says so and does not try', () => {
    const onApply = show(true, true);
    expect(screen.getByRole('status')).toHaveTextContent('build.onlineNotSavable');
    expect(screen.queryByRole('button', { name: 'build.saveAndRestart' })).toBeNull();
    fireEvent.pointerDown(screen.getByLabelText('composer'));
    expect(onApply).not.toHaveBeenCalled();
});
