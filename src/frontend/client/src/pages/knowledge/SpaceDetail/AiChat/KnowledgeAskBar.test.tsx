import type { ReactElement, ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { getSpaceTagsApi } from '~/api/knowledge';
import { fireEvent, render as renderUI, screen, waitFor } from '@testing-library/react';
import { KnowledgeAskBar } from './KnowledgeAskBar';
import { KnowledgeAiBottomDock } from './KnowledgeAiBottomDock';
import { KnowledgeAiInput } from './KnowledgeAiInput';
import { parkChatAsk } from '~/components/Chat/chatAskHandoff';

jest.mock('~/api/knowledge', () => ({ getSpaceTagsApi: jest.fn() }));
function render(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } }, logger: { log: () => {}, warn: console.warn, error: () => {} } });
  return renderUI(ui, { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> });
}

const mockNavigate = jest.fn();
const mockNewConversation = jest.fn();
let mockMobile = false;
let mockModels = [
  { id: '1', name: 'alpha', displayName: 'Provider / Alpha' },
  { id: '2', name: 'beta', displayName: 'Provider / Beta with a long display name' },
];
jest.mock('react-router-dom', () => ({ useNavigate: () => mockNavigate }));
jest.mock('~/components/Chat/chatAskHandoff', () => ({ parkChatAsk: jest.fn() }));
jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
  useNewConvo: () => ({ newConversation: mockNewConversation }),
  usePrefersMobileLayout: () => mockMobile,
  useScrollRevealRef: () => () => {},
}));
jest.mock('recoil', () => ({ useRecoilValue: () => ({ id: 1 }) }));
jest.mock('~/store', () => ({ __esModule: true, default: { chatModel: 'model' } }));
jest.mock('~/hooks/queries/endpoints/queries', () => ({ useGetBsConfig: () => ({ data: { models: mockModels } }) }));
jest.mock('~/hooks/queries/data-provider', () => ({ useGetWorkbenchModelsQuery: () => ({ data: {} }) }));
jest.mock('~/components/Voice/SpeechToText', () => () => null);
jest.mock('~/components/svg', () => ({ SendIcon: () => null }));
jest.mock('~/utils', () => ({ cn: (...classes: string[]) => classes.filter(Boolean).join(' ') }));

beforeEach(() => {
  mockMobile = false;
  jest.mocked(getSpaceTagsApi).mockReset().mockResolvedValue([{ id: 7, name: "Report" }]);
  mockModels = [
    { id: '1', name: 'alpha', displayName: 'Provider / Alpha' },
    { id: '2', name: 'beta', displayName: 'Provider / Beta with a long display name' },
  ];
});

test.each([false, true])('the space dock hands off to the main chat without local history (mobile=%s)', (mobile) => {
  mockMobile = mobile;
  render(<KnowledgeAiBottomDock spaceId="space-1" spaceName="Knowledge" />);
  expect(screen.queryByRole('button', { name: 'com_knowledge.history_chat' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'com_knowledge.create_chat' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'com_ui_expand' })).not.toBeInTheDocument();
  fireEvent.change(screen.getByPlaceholderText('com_knowledge.ask_bar_placeholder'), { target: { value: '  Question  ' } });
  fireEvent.click(screen.getByTestId('send-button'));
  expect(parkChatAsk).toHaveBeenCalledWith({ text: 'Question', modelId: 1, space: { id: 'space-1', name: 'Knowledge' } });
  expect(mockNewConversation).toHaveBeenCalledTimes(1);
  expect(mockNavigate).toHaveBeenCalledWith('/c/new');
});

test('picking a model updates the trigger and hands its ID to the fresh conversation', async () => {
  render(<KnowledgeAskBar spaceId="space-1" spaceName="Knowledge" modelValue={1} />);
  fireEvent.click(screen.getByRole('combobox', { name: 'com_ui_select_model' }));
  fireEvent.click(await screen.findByRole('treeitem', { name: 'modelPicker.unknownProvider' }));
  fireEvent.click(await screen.findByRole('treeitem', { name: mockModels[1].displayName }));
  const trigger = screen.getByRole('combobox', { name: 'com_ui_select_model' });
  expect(trigger.parentElement).toHaveTextContent(mockModels[1].displayName);
  fireEvent.change(screen.getByTestId('knowledge-ai-input'), { target: { value: '  Count the entries  ' } });
  fireEvent.click(screen.getByTestId('send-button'));
  expect(parkChatAsk).toHaveBeenCalledWith({ text: 'Count the entries', modelId: 2, space: { id: 'space-1', name: 'Knowledge' } });
  expect(mockNewConversation).toHaveBeenCalledTimes(1);
  expect(mockNavigate).toHaveBeenCalledWith('/c/new');
});

test('catalog arrival repairs an unavailable initial model and sends the displayed model', async () => {
  const models = mockModels;
  mockModels = [];
  const view = render(<KnowledgeAskBar spaceId="space-1" spaceName="Knowledge" modelValue={99} />);
  expect(screen.getByTestId('knowledge-ai-input')).toBeDisabled();
  mockModels = models;
  view.rerender(<KnowledgeAskBar spaceId="space-1" spaceName="Knowledge" modelValue={99} />);
  await waitFor(() => expect(screen.getByRole('combobox', { name: 'com_ui_select_model' }).parentElement).toHaveTextContent(models[1].displayName));
  fireEvent.change(screen.getByTestId('knowledge-ai-input'), { target: { value: 'Count' } });
  fireEvent.keyDown(screen.getByTestId('knowledge-ai-input'), { key: 'Enter' });
  expect(parkChatAsk).toHaveBeenCalledWith(expect.objectContaining({ modelId: 2 }));
});


test('loads real space tags and transfers the selected tag when asking', async () => {
  render(<KnowledgeAskBar spaceId="12" spaceName="Knowledge" modelValue={1} />);
  const input = screen.getByTestId('knowledge-ai-input');
  fireEvent.change(input, { target: { value: '#' } });
  fireEvent.click(await screen.findByRole('button', { name: /#\s*Report/ }));
  fireEvent.change(input, { target: { value: 'Count' } });
  fireEvent.click(screen.getByTestId('send-button'));
  expect(getSpaceTagsApi).toHaveBeenCalledWith('12');
  expect(parkChatAsk).toHaveBeenCalledWith(expect.objectContaining({ space: { id: '12', name: 'Knowledge', tag: { id: 7, name: 'Report' } } }));
});

function renderTagInput() {
  const onSend = jest.fn();
  render(<KnowledgeAiInput availableTags={[{ id: 7, name: 'Report' }, { id: 8, name: 'Manual' }]}
    onSend={onSend} onStop={jest.fn()} isStreaming={false} />);
  const input = screen.getByTestId('knowledge-ai-input') as HTMLTextAreaElement;
  return { input, onSend };
}

test.each(['mouse', 'keyboard'])('selecting a tag by %s preserves the draft and puts the caret after the tag', (method) => {
  const { input, onSend } = renderTagInput();
  fireEvent.change(input, { target: { value: 'Ask #Repabout this', selectionStart: 8, selectionEnd: 8 } });
  const option = screen.getByRole('button', { name: /#\s*Report/ });
  expect(screen.queryByRole('button', { name: /#\s*Manual/ })).not.toBeInTheDocument();
  fireEvent.keyDown(input, { key: 'Enter', isComposing: true, keyCode: 229 });
  expect(option).toBeInTheDocument();
  if (method === 'mouse') fireEvent.click(option);
  else fireEvent.keyDown(input, { key: 'Enter' });
  const tag = screen.getByText('#Report').closest<HTMLElement>('.dsh-inline-reference');
  expect(tag).toHaveAttribute('data-reference-kind', 'tag');
  expect(tag?.querySelector('svg')).toBeNull();
  expect(input).toHaveFocus();
  expect(input).toHaveValue('Ask about this');
  expect(input.selectionStart).toBe(0);
  expect(input.selectionEnd).toBe(0);
  expect(onSend).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(onSend).toHaveBeenCalledWith('Ask about this', null, { id: 7, name: 'Report' });
});

test('Backspace reaches the tag only at the start, highlights it once, then removes it without editing the question', () => {
  const { input, onSend } = renderTagInput();
  fireEvent.change(input, { target: { value: '#ReportQuestion', selectionStart: 7, selectionEnd: 7 } });
  fireEvent.click(screen.getByRole('button', { name: /#\s*Report/ }));
  const tag = screen.getByText('#Report').closest<HTMLElement>('.dsh-inline-reference');
  const backspace = () => fireEvent.keyDown(input, { key: 'Backspace' });
  input.setSelectionRange(1, 1);
  expect(backspace()).toBe(true);
  expect(tag).not.toHaveAttribute('data-selected');
  input.setSelectionRange(0, 1);
  expect(backspace()).toBe(true);
  input.setSelectionRange(0, 0);

  expect(backspace()).toBe(false);
  expect(tag).toHaveAttribute('data-selected');
  expect(input).toHaveAttribute('data-composer-chip-selected');
  fireEvent.keyDown(input, { key: 'ArrowRight' });
  expect(tag).not.toHaveAttribute('data-selected');
  expect(backspace()).toBe(false);
  fireEvent.pointerDown(input);
  expect(tag).not.toHaveAttribute('data-selected');
  expect(backspace()).toBe(false);
  fireEvent.blur(input);
  expect(tag).not.toHaveAttribute('data-selected');
  expect(backspace()).toBe(false);
  fireEvent.compositionStart(input);
  expect(tag).not.toHaveAttribute('data-selected');
  expect(backspace()).toBe(true);
  fireEvent.compositionEnd(input);

  expect(backspace()).toBe(false);
  expect(tag).toBeInTheDocument();
  expect(backspace()).toBe(false);
  expect(tag).not.toBeInTheDocument();
  expect(input).toHaveValue('Question');
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(onSend).toHaveBeenCalledWith('Question', null, undefined);
});

test('Delete keeps the empty-tag action and leaves whitespace to normal editing', () => {
  const { input } = renderTagInput();
  fireEvent.change(input, { target: { value: '#Rep' } });
  fireEvent.click(screen.getByRole('button', { name: /#\s*Report/ }));
  const tag = screen.getByText('#Report').closest<HTMLElement>('.dsh-inline-reference');
  const deleteForward = () => fireEvent.keyDown(input, { key: 'Delete' });
  fireEvent.change(input, { target: { value: ' ', selectionStart: 0, selectionEnd: 0 } });
  expect(deleteForward()).toBe(true);
  expect(tag).not.toHaveAttribute('data-selected');
  fireEvent.change(input, { target: { value: '' } });
  expect(deleteForward()).toBe(false);
  expect(tag).toHaveAttribute('data-selected');
  expect(deleteForward()).toBe(false);
  expect(tag).not.toBeInTheDocument();
});

test('native backward deletion without keydown follows the same two-step action outside IME composition', () => {
  const { input } = renderTagInput();
  fireEvent.change(input, { target: { value: '#Rep' } });
  fireEvent.click(screen.getByRole('button', { name: /#\s*Report/ }));
  const tag = screen.getByText('#Report').closest<HTMLElement>('.dsh-inline-reference');
  const deleteBackward = (isComposing = false) => fireEvent(input, new InputEvent('beforeinput', {
    bubbles: true, cancelable: true, inputType: 'deleteContentBackward', isComposing,
  }));
  expect(deleteBackward(true)).toBe(true);
  expect(tag).not.toHaveAttribute('data-selected');
  expect(deleteBackward()).toBe(false);
  expect(tag).toHaveAttribute('data-selected');
  expect(deleteBackward()).toBe(false);
  expect(tag).not.toBeInTheDocument();
});

test('shows loading instead of an empty tag list while the request is pending', async () => {
  jest.mocked(getSpaceTagsApi).mockReturnValue(new Promise(() => {}));
  render(<KnowledgeAskBar spaceId="12" spaceName="Knowledge" modelValue={1} />);
  fireEvent.change(screen.getByTestId('knowledge-ai-input'), { target: { value: '#' } });
  expect(await screen.findByText('com_ui_loading')).toBeInTheDocument();
  expect(screen.queryByText('com_knowledge.no_matched_tags')).not.toBeInTheDocument();
});

test('shows tag request failure and lets the user retry', async () => {
  jest.mocked(getSpaceTagsApi).mockRejectedValueOnce(new Error('network'));
  render(<KnowledgeAskBar spaceId="12" spaceName="Knowledge" modelValue={1} />);
  fireEvent.change(screen.getByTestId('knowledge-ai-input'), { target: { value: '#' } });
  expect(await screen.findByRole('alert')).toHaveTextContent('com_knowledge.load_tags_failed');
  jest.mocked(getSpaceTagsApi).mockResolvedValue([{ id: 7, name: 'Report' }]);
  fireEvent.click(screen.getByRole('button', { name: 'com_ui_retry' }));
  expect(await screen.findByRole('button', { name: /#\s*Report/ })).toBeInTheDocument();
});
