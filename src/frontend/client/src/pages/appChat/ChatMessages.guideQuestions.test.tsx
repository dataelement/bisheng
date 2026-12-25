import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import ChatMessages from './ChatMessages';
import { emitAreaTextEvent } from './useAreaText';

let mockFlowType = 10;
let mockRunning = { guideWord: ['Example question'], error: { code: '', data: null }, inputDisabled: false, inputForm: false as boolean | object };
let mockMessages: object[] = [];
jest.mock('recoil', () => ({ useRecoilValue: (key: string) => key === 'running' ? mockRunning : key === 'chat' ? { flow: { flow_type: mockFlowType } } : {} }));
jest.mock('./store/atoms', () => ({ currentRunningState: 'running', currentChatState: 'chat', bishengConfState: 'config' }));
jest.mock('~/store', () => ({ __esModule: true, default: { LaTeXParsing: 'latex' } }));
jest.mock('./useMessages', () => ({ useMessage: () => ({ messages: mockMessages, chatId: 'app-chat', messageScrollRef: { current: null } }) }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useAuthContext: () => ({ user: { id: '7', username: 'Viewer', avatar: '/private-avatar.png' } }) }));
jest.mock('@bisheng/chat', () => ({
  ConversationMessages: () => null,
  SuggestedQuestions: ({ questions, onSelect }: { questions: string[]; onSelect: (value: string) => void }) => <>{questions.map(question => <button key={question} onClick={() => onSelect(question)}>{question}</button>)}</>,
}));
jest.mock('~/components/Chat/Messages/DeepThinkingGroup', () => ({ __esModule: true, default: () => null }));
jest.mock('~/components/Chat/DataAnswer', () => ({ parseQueryResult: () => null, QueryDetail: () => null, DataAnswer: ({ children }: { children: (extras: object) => React.ReactNode }) => <>{children({})}</> }));
jest.mock('~/components/Chat/MessageSelection', () => ({ SelectionMessagesProvider: ({ children }: React.PropsWithChildren) => <>{children}</>, SelectAllBelowBanner: () => null, MessageCheckbox: () => null }));
jest.mock('./components/ClientChatMarkdown', () => ({ ClientChatMarkdown: ({ content }: { content: string }) => <>{content}</> }));
jest.mock('./components/ClientMessageFooter', () => ({ ClientMessageFooter: () => null }));
jest.mock('./components/ClientMessageAttachments', () => ({ ClientMessageAttachments: () => null }));
jest.mock('./components/ClientUserActions', () => ({ ClientUserActions: () => null }));
jest.mock('./components/InputForm', () => ({ __esModule: true, default: () => <div>Workflow form</div> }));
jest.mock('./useAreaText', () => ({ emitAreaTextEvent: jest.fn(), EVENT_TYPE: { INPUT_SUBMIT: 'input_submit' } }));

beforeEach(() => {
  mockMessages = [];
  mockFlowType = 10;
  mockRunning = { guideWord: ['Example question'], error: { code: '', data: null }, inputDisabled: false, inputForm: false };
  jest.clearAllMocks();
});

function open(readOnly = false) {
  return render(<ChatMessages title="Assistant" logo={null} readOnly={readOnly} />);
}

it('shows guide questions with the normal empty error object and submits the selected question', () => {
  open();
  fireEvent.click(screen.getByRole('button', { name: 'Example question' }));
  expect(emitAreaTextEvent).toHaveBeenCalledWith({ action: 'input_submit', data: 'Example question' });
});

it.each(['error', 'disabled', 'form', 'readOnly'])('hides guide questions while %s', reason => {
  if (reason === 'error') mockRunning.error.code = '13010';
  if (reason === 'disabled') mockRunning.inputDisabled = true;
  if (reason === 'form') mockRunning.inputForm = {};
  open(reason === 'readOnly');
  expect(screen.queryByRole('button', { name: 'Example question' })).not.toBeInTheDocument();
});

it.each([[true, 1], [false, 0]])('shows the workflow form only without an error (visible=%s)', (visible, count) => {
  mockRunning.inputForm = true;
  if (!visible) mockRunning.error.code = '13010';
  open();
  expect(screen.queryAllByText('Workflow form')).toHaveLength(count);
});

it('leaves guide questions and forms to the welcome layout for assistants (AC-01)', () => {
  mockFlowType = 5;
  mockRunning.inputForm = true;
  open();
  expect(screen.queryByRole('button', { name: 'Example question' })).not.toBeInTheDocument();
  expect(screen.queryByText('Workflow form')).not.toBeInTheDocument();
});

it.each([5, 10])('shows a question as a bubble and an answer without repeating names (flow type %s, AC-04)', flowType => {
  mockFlowType = flowType;
  mockMessages = [
    { id: 1, category: 'question', is_bot: false, message: 'What is new?', user_name: 'Public author' },
    { id: 2, category: 'answer', is_bot: true, message: 'Nothing.' },
  ];
  open();
  expect(screen.getByText('What is new?')).toHaveClass('dsh-user-bubble');
  expect(screen.getByText('Nothing.')).toHaveClass('message-content');
  expect(screen.queryByText('Assistant')).not.toBeInTheDocument();
  expect(screen.queryByText('Public author')).not.toBeInTheDocument();
});
