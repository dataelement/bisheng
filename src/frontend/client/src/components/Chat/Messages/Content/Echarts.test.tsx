import { render, screen, waitFor } from '@testing-library/react';
import ECharts from './Echarts';
import { loadScript } from './Mermaid';

jest.mock('./Mermaid', () => ({ loadScript: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key, useScrollRevealRef: () => null }));
jest.mock('~/components/ui', () => ({ Button: 'button' }));
jest.mock('~/utils', () => ({ copyText: jest.fn() }));

it('shows unsupported options as text and renders a completed chart', async () => {
  const chart = { setOption: jest.fn(), resize: jest.fn(), dispose: jest.fn() };
  jest.mocked(loadScript).mockResolvedValue({ init: () => chart });
  const source = '{label: {formatter: x => x}}';
  const view = render(<ECharts option={source} />);
  expect(screen.getByText(source, { selector: 'code' })).toBeTruthy();
  expect(loadScript).not.toHaveBeenCalled();
  view.rerender(<ECharts option="{series:[{type:'bar',data:[1,2]}]}" />);
  await waitFor(() => expect(chart.setOption).toHaveBeenCalledWith({ series: [{ type: 'bar', data: [1, 2] }] }));
  view.unmount();
  expect(chart.dispose).toHaveBeenCalledTimes(1);
});
