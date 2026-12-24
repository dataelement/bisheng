import { expect, it, vi } from 'vitest';
import { mountChart, parseChartOption } from './chartOption';

it.each(['bar', 'line', 'pie', 'scatter'])('preserves %s data and labels', type => {
  const option = { title: { text: 'Monthly totals' }, series: [{ type, data: [0, 1.5, -3], label: { formatter: '{c}%' } }] };
  expect(parseChartOption(JSON.stringify(option))).toEqual(option);
});

it('accepts legacy data literals and renders template tooltips as canvas text', () => {
  expect(parseChartOption(`{ // chart
    tooltip: {trigger: 'axis', formatter: '{b}<br/>{c}'}, series: [{type:'line', data:[1,2,],}], };`))
    .toEqual({ tooltip: { trigger: 'axis', formatter: '{b}\n{c}', renderMode: 'richText' }, series: [{type:'line', data:[1,2]}] });
});

it.each(['{', 'null', '[]', '{series: getSeries()}', '{label:{formatter: x => x}}',
  '{constructor: {}}', '{title:{link:"file:///example"}}'])('falls back to source for %s', source => {
  expect(parseChartOption(source)).toBeNull();
});

it('keeps declarative tools and ordinary title links', () => {
  expect(parseChartOption("{title:{link:'/help'},toolbox:{feature:{dataView:{},saveAsImage:{}}}}"))
    .toEqual({ title: { link: '/help' }, toolbox: { feature: { saveAsImage: {} } } });
});

it('disposes an instance if the library rejects the data', () => {
  const dispose = vi.fn();
  const runtime = { init: () => ({ dispose, setOption: () => { throw new Error('bad chart'); } }) };
  expect(() => mountChart(runtime, {} as HTMLElement, {})).toThrow('bad chart');
  expect(dispose).toHaveBeenCalledOnce();
});

it('renders real SVGs with the bundled ECharts runtime', async () => {
  const asset = '../assets/echarts.min.js';
  const vendor = await import(asset);
  const runtime = (vendor.default ?? vendor) as {
    init: (node: null, theme: null, opts: object) => {
      setOption: (data: unknown) => void; renderToSVGString: () => string; dispose: () => void;
    }
  };
  for (const type of ['line', 'bar', 'pie', 'scatter']) {
    const chart = runtime.init(null, null, { renderer: 'svg', ssr: true, width: 600, height: 400 });
    try {
      const axes = type === 'pie' ? {} : { xAxis: { type: 'category', data: ['A','B'] }, yAxis: {} };
      chart.setOption(parseChartOption(JSON.stringify({
        ...axes, animation: false, title: { text: type }, tooltip: {}, series: [{ type, data: [4, 7] }],
      })));
      const svg = chart.renderToSVGString();
      expect(svg).toContain('>' + type + '</text>');
      expect(svg).toContain('<path');
    } finally {
      chart.dispose();
    }
  }
});

it('preserves linked axes, datasets and responsive options', () => {
  const data = { baseOption: { axisPointer: { link: [{ xAxisIndex: 'all' }] },
    dataset: { source: [{ name: 'A', link: 12 }] } }, media: [{ option: { legend: { show: false } } }] };
  expect(parseChartOption(JSON.stringify(data))).toEqual(data);
});
