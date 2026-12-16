import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { normalizeHistory } from '../core/normalizeHistory';
import { ConversationMessages } from './ConversationMessages';

afterEach(cleanup);
for (const mode of ['assistant', 'workflow'] as const) {
  it(`shows ${mode} runtime notices outside the answer content`, () => {
    const message = mode === 'assistant' ? '{"ok":true}' : { msg: '{"ok":true}', runtime_warnings: ['Executor unavailable'] };
    const messages = normalizeHistory([{ category: 'answer', is_bot: true, message,
      extra: mode === 'assistant' ? JSON.stringify({ answer_format: 'text', runtime_warnings: ['Executor unavailable'] }) : '' }], { mode, sessionKey: 's' });
    render(<ConversationMessages messages={messages} canExecute={false}
      labels={{ confirm: 'Confirm', confirmed: 'Confirmed', thinking: 'Thinking', completed: 'Done' }}
      slots={{ content: text => <pre data-testid="answer-content">{text}</pre> }} />);
    expect(screen.getByTestId('answer-content').textContent).toBe('{"ok":true}');
    expect(screen.getByRole('status').textContent).toBe('Executor unavailable');
    expect(messages[0].text).toBe('{"ok":true}');
  });
}
