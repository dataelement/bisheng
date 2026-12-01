import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { ProcurementCenterGate } from './ProcurementCenterGate';

const mockGet = jest.fn();
jest.mock('~/api/request', () => ({
  __esModule: true,
  default: { get: (...args: unknown[]) => mockGet(...args) },
}));
jest.mock('~/hooks/AuthContext', () => ({ useAuthContext: () => ({ user: { id: 28 } }) }));

test.each([
  [true, 'restricted workbench content'],
  [false, 'access denied'],
])('the direct route applies the server decision %s', async (allowed, expected) => {
  mockGet.mockResolvedValue({ status_code: 200, data: { allowed } });
  const client = new QueryClient({ defaultOptions: { queries: { cacheTime: 0 } } });
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/procurement']}>
        <Routes>
          <Route path="/403" element={<div>access denied</div>} />
          <Route
            path="/procurement"
            element={<ProcurementCenterGate>restricted workbench content</ProcurementCenterGate>}
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  expect(await screen.findByText(expected)).toBeDefined();
  expect(mockGet).toHaveBeenCalledWith('/api/v1/zhgyl/procurement-center/access', expect.anything());
});
