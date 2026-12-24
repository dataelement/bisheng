import { expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import ECharts from './Echarts';
import { loadScript } from './Mermaid';

vi.mock('./Mermaid', () => ({ loadScript: vi.fn() }));
vi.mock('@/components/bs-icons/loading/LoadingState', () => ({ LoadingState: () => null }));
vi.mock('@bisheng/ui', () => ({ Button: 'button' }));
vi.mock('@/utils', () => ({ copyText: vi.fn() }));

it('shows unsupported options as text and renders a completed chart', async () => {
  const chart = { setOption: vi.fn(), resize: vi.fn(), dispose: vi.fn() };
  vi.mocked(loadScript).mockResolvedValue({ init: () => chart });
  const source = '{label: {formatter: x => x}}';
  const view = render(<ECharts option={source} />);
  expect(screen.getByText(source, { selector: 'code' })).toBeTruthy();
  expect(loadScript).not.toHaveBeenCalled();
  view.rerender(<ECharts option="{series:[{type:'bar',data:[1,2]}]}" />);
  await waitFor(() => expect(chart.setOption).toHaveBeenCalledWith({ series: [{ type: 'bar', data: [1, 2] }] }));
  view.unmount();
  expect(chart.dispose).toHaveBeenCalledTimes(1);
});
