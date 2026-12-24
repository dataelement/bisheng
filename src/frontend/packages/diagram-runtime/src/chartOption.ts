import JSON5 from 'json5';

type Option = Record<string, unknown>;

function isRecord(value: unknown): value is Option {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// JSON5 accepts common model output (comments, bare keys, trailing commas)
// without evaluating expressions. ECharts also has HTML and navigation features.
function sanitize(key: string, value: unknown): unknown {
  if (key === '__proto__' || key === 'constructor' || key === 'prototype') {
    throw new Error('Invalid option key');
  }
  if (key === 'title') {
    // Only title links navigate. axisPointer.link contains axis bindings.
    for (const title of Array.isArray(value) ? value : [value]) {
      if (!isRecord(title)) continue;
      for (const href of [title.link, title.sublink]) {
        if (href == null || href === '') continue;
        if (typeof href !== 'string' || !['http:', 'https:'].includes(new URL(href, 'https://localhost/').protocol)) {
          throw new Error('Invalid chart link');
        }
      }
    }
  }
  if (key === 'tooltip') {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (!isRecord(item)) continue;
      item.renderMode = 'richText';
      if (typeof item.formatter === 'string') {
        item.formatter = item.formatter.replace(/<br\s*\/?>/gi, '\n');
      }
    }
  }
  if (key === 'feature' && isRecord(value)) delete value.dataView;
  return value;
}

export function parseChartOption(source: string): Option | null {
  try {
    const option: unknown = JSON5.parse(source.trim().replace(/;$/, ''), sanitize);
    return isRecord(option) ? option : null;
  } catch {
    // Incomplete streamed data and script-based configs stay visible as source.
    return null;
  }
}

export interface ChartInstance { setOption: (option: unknown) => void; dispose: () => void; resize: () => void }
export interface EchartsRuntime { init: (node: HTMLElement) => ChartInstance }

export function mountChart(runtime: unknown, node: HTMLElement, option: Option): ChartInstance {
  const library = runtime as EchartsRuntime | undefined;
  if (typeof library?.init !== 'function') throw new Error('Echarts runtime is unavailable');
  const chart = library.init(node);
  try {
    chart.setOption(option);
    return chart;
  } catch (error) {
    chart.dispose();
    throw error;
  }
}
