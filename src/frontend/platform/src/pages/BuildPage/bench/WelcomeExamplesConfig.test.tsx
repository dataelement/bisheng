import { fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { expect, it, vi } from 'vitest';
import type { WelcomeExample } from '@bisheng/chat/welcome-examples';
import { WelcomeExamplesConfig } from './WelcomeExamplesConfig';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en-US' } }) }));
vi.mock('@/components/bs-ui/alertDialog/useConfirm', () => ({
  bsConfirm: ({ onOk }: { onOk: (next: () => void) => void }) => onOk(() => undefined),
}));

const onChange = vi.fn();
function Host({ initial = null }: { initial?: WelcomeExample[] | null }) {
  const [items, setItems] = useState(initial);
  return <WelcomeExamplesConfig items={items} onChange={(next) => { onChange(next); setItems(next); }} />;
}

it('starts from the built-in examples, saves edits as a custom list and restores the defaults', () => {
  render(<Host />);
  expect(screen.getAllByRole('listitem')).toHaveLength(10);
  expect(screen.queryByRole('button', { name: 'chatConfig.welcomeExamples.restore' })).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'edit Catch up on AI news' }));
  const dialog = within(screen.getByRole('dialog'));
  const confirm = dialog.getByRole('button', { name: 'confirm' });
  const name = dialog.getByLabelText('chatConfig.welcomeExamples.name');
  fireEvent.change(name, { target: { value: '   ' } });
  expect(confirm).toBeDisabled();
  fireEvent.change(name, { target: { value: ' Our news ' } });
  fireEvent.click(confirm);
  const saved = onChange.mock.lastCall![0] as WelcomeExample[];
  expect(saved).toHaveLength(10);
  expect(saved[1]).toMatchObject({ id: 'ai-brief', title: 'Our news', icon: 'news' });

  fireEvent.click(screen.getByRole('button', { name: 'chatConfig.welcomeExamples.restore' }));
  expect(onChange).toHaveBeenLastCalledWith(null);
});

it('adds and deletes examples', () => {
  render(<Host initial={[]} />);
  expect(screen.getByText('chatConfig.welcomeExamples.empty')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'chatConfig.welcomeExamples.add' }));
  const dialog = within(screen.getByRole('dialog'));
  fireEvent.change(dialog.getByLabelText('chatConfig.welcomeExamples.name'), { target: { value: 'Case' } });
  fireEvent.change(dialog.getByLabelText('chatConfig.welcomeExamples.prompt'), { target: { value: 'Do it' } });
  fireEvent.click(dialog.getByRole('switch'));
  fireEvent.click(dialog.getByRole('button', { name: 'confirm' }));
  expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ title: 'Case', prompt: 'Do it', deepResearch: true })]);
  fireEvent.click(screen.getByRole('button', { name: 'delete Case' }));
  expect(onChange).toHaveBeenLastCalledWith([]);
});

it('stops adding at the limit', () => {
  render(<Host initial={Array.from({ length: 20 }, (_, i) => ({ id: `${i}`, title: `T${i}`, prompt: 'p', deepResearch: false }))} />);
  expect(screen.getByRole('button', { name: 'chatConfig.welcomeExamples.add' })).toBeDisabled();
});
