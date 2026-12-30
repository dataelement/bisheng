import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ConnectionsPane } from './ConnectionsPane';

const mockConfirm = jest.fn();
const mockDisconnect = jest.fn();
jest.mock('~/hooks/useLocalize', () => ({ __esModule: true, default: () => (key: string) => key }));
jest.mock('~/Providers/ConfirmContext', () => ({ useConfirm: () => mockConfirm }));
jest.mock('~/api/mcp', () => ({
  listMcpConnections: () => Promise.resolve([{ tool_type_id: 4, name: 'Desk', enterprise: 'ACME', account: 'a***', status: 'connected' }]),
  disconnectMcp: (id: number) => mockDisconnect(id),
}));

it('AC-24/25 requires confirmation and distinguishes local disconnect from remote revocation', async () => {
  render(<ConnectionsPane />);
  expect(await screen.findByText('ACME · a***')).toBeInTheDocument();
  mockConfirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  mockDisconnect.mockResolvedValue({ revoked: false });
  const button = screen.getByText('mcpConnections.disconnect');
  fireEvent.click(button);
  await waitFor(() => expect(mockConfirm).toHaveBeenCalledTimes(1));
  expect(mockDisconnect).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(await screen.findByText('mcpConnections.revokeManually')).toBeInTheDocument();
  expect(screen.getByText('mcpConnections.disconnected')).toBeInTheDocument();
  expect(mockDisconnect).toHaveBeenCalledWith(4);
  expect(screen.queryByText('ACME · a***')).toBeNull();
  expect(screen.queryByText('mcpConnections.disconnect')).toBeNull();
});
