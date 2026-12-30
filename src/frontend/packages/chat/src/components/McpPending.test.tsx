import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { McpPending, type McpRequest, openMcpAuthorization } from './McpPending';

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const card: McpRequest = {
  id: 'request', chat_id: 'first', service_name: 'Desk', tool_name: 'close',
  status: 'connect', purpose: 'Service desk', scopes: ['tickets'],
};
function setup(initial: McpRequest) {
  const actions = {
    list: vi.fn().mockResolvedValue([initial]),
    authorize: vi.fn(), resume: vi.fn(), cancel: vi.fn(),
  };
  const props = { actions, translate: (key: string) => key, active: false };
  const view = render(<McpPending chatId="first" {...props} />);
  return { ...actions, changeChat: (id: string) => view.rerender(<McpPending chatId={id} {...props} />) };
}

it('AC-15/17 never resumes on callback, locks clicks and requires a separate write confirmation', async () => {
  const { list, resume } = setup(card);
  await screen.findByText('shared:mcpPending.authorize');
  list.mockResolvedValue([{ ...card, status: 'connected', account: 'a***' }]);
  fireEvent.focus(window);
  const button = await screen.findByText('shared:mcpPending.continue');
  expect(resume).not.toHaveBeenCalled();
  const write = { ...card, status: 'confirm', arguments: { number: 'A-102' } };
  list.mockResolvedValue([write]);
  resume.mockResolvedValue(write);
  fireEvent.click(button);
  fireEvent.click(button);
  await screen.findByText(/A-102/);
  expect(resume).toHaveBeenCalledTimes(1);
  expect(resume).toHaveBeenCalledWith('request', false);
  const unknown = { ...card, status: 'unknown' };
  list.mockResolvedValue([unknown]);
  resume.mockResolvedValue(unknown);
  fireEvent.click(screen.getByText('shared:mcpPending.submit'));
  await screen.findByText('shared:mcpPending.unknown');
  expect(resume).toHaveBeenLastCalledWith('request', true);
  expect(screen.queryByText('shared:mcpPending.submit')).toBeNull();
});

it('AC-13/16 cancels without executing and hides other conversations', async () => {
  const { list, changeChat, cancel, resume } = setup({ ...card, status: 'connected' });
  cancel.mockResolvedValue({ ...card, status: 'cancelled' });
  fireEvent.click(await screen.findByText('shared:mcpPending.later'));
  expect(cancel).toHaveBeenCalledWith('request');
  changeChat('other');
  await waitFor(() => expect(list).toHaveBeenLastCalledWith('other', expect.anything()));
  expect(screen.queryByText(/Desk/)).toBeNull();
  expect(resume).not.toHaveBeenCalled();
});

it('AC-12/15 closes a pending authorization if the user leaves the original chat', async () => {
  const tab = { close: vi.fn(), opener: {}, location: { replace: vi.fn() } };
  vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
  const { authorize, changeChat } = setup(card);
  let resolve = () => {};
  authorize.mockReturnValue(new Promise(done => { resolve = () => done({ authorization_url: 'https://issuer.test/auth' }); }));
  fireEvent.click(await screen.findByText('shared:mcpPending.authorize'));
  changeChat('other');
  resolve();
  await waitFor(() => expect(tab.close).toHaveBeenCalled());
  expect(tab.location.replace).not.toHaveBeenCalled();
});

it('AC-22 distinguishes newly requested access from all requested scopes before authorization', async () => {
  const { authorize } = setup({ ...card, scopes: ['tickets', 'write'], additional_scopes: ['write'] });
  expect(await screen.findByText('shared:mcpPending.additionalScopes · write')).toBeTruthy();
  expect(screen.getByText('shared:mcpPending.scopes · tickets, write')).toBeTruthy();
  expect(authorize).not.toHaveBeenCalled();
});

it('AC-12/30 opens only HTTPS addresses with no opener or credentials', async () => {
  const tab = { close: vi.fn(), opener: {}, location: { replace: vi.fn() } };
  vi.spyOn(window, 'open').mockReturnValue(tab as unknown as Window);
  for (const authorization_url of ['javascript:alert(1)', 'https://user:password@example.test/']) {
    expect(await openMcpAuthorization(async () => ({ authorization_url }))).toBe(false);
  }
  expect(tab.location.replace).not.toHaveBeenCalled();
  expect(await openMcpAuthorization(async () => ({ authorization_url: 'https://issuer.test/auth' }))).toBe(true);
  expect(tab.opener).toBeNull();
  expect(tab.location.replace).toHaveBeenCalledWith('https://issuer.test/auth');
});

it('AC-11/15 waits for the server conversation id and drops a delayed response after navigation', async () => {
  let finish: (rows: McpRequest[]) => void = () => undefined;
  const actions = {
    list: vi.fn().mockImplementationOnce(() => new Promise<McpRequest[]>(resolve => { finish = resolve; })).mockResolvedValue([]),
    authorize: vi.fn(), resume: vi.fn(), cancel: vi.fn(),
  };
  const view = (chatId: string) => <McpPending actions={actions} chatId={chatId} active translate={key => key} />;
  const { rerender } = render(view('new'));
  expect(actions.list).not.toHaveBeenCalled();
  rerender(view('first'));
  expect(actions.list).toHaveBeenCalledWith('first', expect.anything());
  rerender(view('second'));
  finish([card]);
  await waitFor(() => expect(actions.list).toHaveBeenCalledWith('second', expect.anything()));
  expect(screen.queryByText(/Desk/)).toBeNull();
  expect(actions.resume).not.toHaveBeenCalled();
});
