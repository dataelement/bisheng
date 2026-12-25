/* eslint-disable no-restricted-syntax -- fixtures are the Chinese text the tool returns and the model writes */
import { cleanup, fireEvent, screen, within } from '@testing-library/react';
import { renderInHost as renderWith } from '../steps/testHost';
import { createElement, type ElementType, type ReactElement, type ReactNode } from 'react';
import { analyzeAnswer } from './analyzeAnswer';
import { DataAnswer } from './DataAnswer';
import { findNumbers, markdownTables } from './matchNumbers';
import { formatCell, formatSql, parseQueryResult, toDataCall } from './queryResult';
import { rehypeDataAnswer } from './rehypeDataAnswer';
import { shapeOf } from './resultShape';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
afterEach(cleanup);

// Copy is the key followed by its values.
const renderInHost = (element: ReactElement) => renderWith(element, {
  localize: (key, values) => [key, ...Object.values(values ?? {})].join(' '),
});


const output = (csv: string, extra = '') => {
  const rows = csv.trim().split('\n').length - 1;
  return `返回 ${rows} 行，来自数据源「销售数据」。${extra}第 2 行起为 CSV。\n${csv.trim()}\n`;
};
const call = (csv: string, args: Record<string, string> = {}, extra = '') =>
  toDataCall({ sql: 'select 1', ...args }, [{ text: output(csv, extra) }]);
const parse = (csv: string, args = {}, extra = '') => parseQueryResult(call(csv, args, extra))!;

const REGIONS = 'region,total_sales\n华南,12500745.60\n华东,10175923.20\n西南,2733722.40\n华北,2196787.60';
const PRODUCTS = '产品,销售额\n边缘服务器,17097480.00\n视觉相机,5141880.00\n工业网关,2866912.00\n控制器,1837437.00\n电源模块,437308.80\n温度传感器,226161.00';

describe('reading a result', () => {
  it('keeps commas, quotes, line breaks and empty cells', () => {
    const raw = '返回 2 行。第 2 行起为 CSV。\na,b\n"x,""y""\nz",\n"",2\n';
    expect(parseQueryResult(toDataCall({}, raw))?.rows).toEqual([['x,"y"\nz', ''], ['', '2']]);
  });

  it('gives up on a refusal, a cut result and other text', () => {
    expect(parseQueryResult(toDataCall({}, '没有可查询的数据。'))).toBeNull();
    expect(parseQueryResult(toDataCall({}, '返回 9 行。第 2 行起为 CSV。\na\n1\n'))).toBeNull();
    expect(parseQueryResult(toDataCall({}, null))).toBeNull();
    expect(analyzeAnswer('123,456', [toDataCall({}, 'x')])).toBeNull();
  });

  it('does not treat codes and periods as amounts', () => {
    expect(parse('订单编号,year,销售额\n1001,2026,5\n1002,2025,6').kinds).toEqual(['text', 'date', 'number']);
    expect(parse('部门,编码\n甲,001\n乙,002').kinds).toEqual(['text', 'text']);
  });

  it('formats without losing digits', () => {
    expect(formatCell('12345678901234567890.50', 'number')).toBe('12,345,678,901,234,567,890.50');
    expect(formatCell('33.20685280638193', 'number')).toBe('33.21');
    expect(formatCell('0.000123', 'number')).toBe('0.000123');
    expect(formatCell('2026-01-01 00:00:00', 'date')).toBe('2026-01-01');
  });

  it('breaks one-line SQL by clause, but not inside parentheses or quotes', () => {
    expect(formatSql("select a, (select max(b) from t) from x where c = ' from y' order by a"))
      .toBe("select a, (select max(b) from t)\nfrom x\nwhere c = ' from y'\norder by a");
  });
});

describe('choosing a form', () => {
  const kind = (csv: string, args = {}, extra = '') => shapeOf(parse(csv, args, extra)).kind;
  const months = 'ym,region,amount\n2026-01,华东,3\n2026-01,华北,1\n2026-02,华东,4\n2026-02,华北,2';

  it('follows the data', () => {
    expect(kind(REGIONS)).toBe('bars');
    expect(kind('orders,amount\n548,27607178.80')).toBe('figures');
    expect(kind('ym,amount\n2026-01,3\n2026-02,4\n2026-03,2')).toBe('lines');
    expect(kind(months)).toBe('lines');
    expect(kind('产品,销售额,成本\n甲,3,2\n乙,4,1')).toBe('table');
    expect(shapeOf({ ...parse(REGIONS), rows: [] }).kind).toBe('none');
  });

  it('follows the hint only when the data supports it', () => {
    expect(kind(PRODUCTS, { display: 'share' })).toBe('share');
    expect(kind('产品,变化\n甲,3\n乙,-4', { display: 'share' })).toBe('bars');
    expect(kind(PRODUCTS, { display: 'share' }, '已达到行数上限，结果不完整；请缩小范围。')).toBe('bars');
    expect(kind(REGIONS, { display: 'line' })).toBe('bars');
    expect(kind(REGIONS, { display: 'pie' })).toBe('bars');
    expect(kind(REGIONS, { display: 'table' })).toBe('table');
  });

  it('draws no line when a point would have two values', () => {
    expect(kind('ym,region,amount\n2026-01,华东,3\n2026-01,华东,1\n2026-02,华东,4', { display: 'line', x_column: 'ym' })).toBe('table');
  });

  it('puts periods in order whatever the query order', () => {
    const shape = shapeOf(parse('ym,amount\n2026-03,3\n2026-01,4\n2026-02,2'));
    expect(shape.kind === 'lines' && shape.ticks).toEqual(['2026-01', '2026-02', '2026-03']);
  });
});

describe('finding numbers', () => {
  const found = (text: string) => findNumbers(text).map((token) => text.slice(token.start, token.end));

  it('skips years, dates, versions, codes and short numbers', () => {
    expect(found('2026 年 1 月有 12 单，2026-01-15，v3.2.105，A1234，共 2025，10:300')).toEqual([]);
  });

  it('leaves the dash of a range out of the number', () => {
    expect(found('在 52 万 -108 万元波动，12.8 万-27.6 万，32.4%-33.2%')).toEqual(['108 万', '12.8 万', '27.6 万', '32.4%', '33.2%']);
    expect(found('利润为 -108 万元')).toEqual(['-108 万']);
  });

  it('reads separators, signs and units', () => {
    expect(found('为 12,500,745.60 元，约 219.68 万元，占 45.3%，减少 -497,186.40')).toEqual(['12,500,745.60', '219.68 万', '45.3%', '-497,186.40']);
  });
});

interface Hast { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Hast[] }

/** react-markdown is ESM only and jest cannot load it: paragraphs and tables are enough here. */
function hast(content: string): Hast {
  const text = (value: string): Hast => ({ type: 'text', value: value.replace(/\*\*/g, '') });
  const element = (tagName: string, children: Hast[]): Hast => ({ type: 'element', tagName, properties: {}, children });
  return element('div', content.split('\n\n').map((block) => {
    if (block.startsWith('```')) return element('pre', [text(block)]);
    const [table] = markdownTables(block);
    return table
      ? element('table', table.map((row, r) => element('tr', row.map((cell) => element(r ? 'td' : 'th', [text(cell)])))))
      : element('p', [text(block)]);
  }));
}

const ATTRIBUTES: Record<string, string> = { dataC: 'data-c', dataQuery: 'data-query', ariaLabel: 'aria-label' };

function toReact(node: Hast, components: Record<string, ElementType>, key = 0): ReactNode {
  if (node.type === 'text') return node.value;
  const props = Object.fromEntries(Object.entries(node.properties ?? {})
    .map(([name, value]) => [ATTRIBUTES[name] ?? name, Array.isArray(value) ? value.join(' ') : value]));
  return createElement(components[node.tagName!] ?? node.tagName!, { ...props, key },
    ...(node.children ?? []).map((child, i) => toReact(child, components, i)));
}

function show(content: string, calls = [call(REGIONS)], streaming = false) {
  const text = (extras: { extraRehypePlugins?: unknown[]; extraComponents?: Record<string, ElementType> }): ReactNode => {
    const tree = hast(content);
    const [plugin] = (extras.extraRehypePlugins ?? []) as [typeof rehypeDataAnswer, Parameters<typeof rehypeDataAnswer>[0]][];
    if (plugin) plugin[0](plugin[1])(tree);
    return toReact(tree, extras.extraComponents ?? {});
  };
  return renderInHost(<DataAnswer content={content} calls={calls} streaming={streaming}>{text}</DataAnswer>);
}

const marks = () => [...document.querySelectorAll('.data-number')].map((mark) => [mark.textContent, mark.getAttribute('data-c')]);

describe('an answer', () => {
  it('links the numbers that equal a cell and leaves derived ones alone', () => {
    show('**华南**最高，为 12,500,745.60 元，占 45.3%；华北约 219.68 万元，合计 27,607,178.80 元。');
    expect(marks()).toEqual([['12,500,745.60', '0:0-1'], ['219.68 万', '0:3-1']]);
    expect(screen.getByTestId('data-result').getAttribute('data-shape')).toBe('bars');
  });

  it('links a percentage once the page derives the same share', () => {
    show('边缘服务器占 61.9%，视觉相机占 19.6%。', [call(PRODUCTS, { display: 'share' })]);
    expect(marks()).toEqual([['61.9%', '0:0-2']]);
  });

  it('opens the SQL and highlights the value when a number is clicked', () => {
    show('华南最高，为 12,500,745.60 元。');
    fireEvent.click(screen.getByText('12,500,745.60', { selector: 'button' }));
    expect(document.querySelector('.data-row.is-on')?.textContent).toContain('华南');
    expect(document.querySelector('.data-detail pre')?.textContent).toContain('select 1');
    fireEvent.keyDown(screen.getByTestId('data-answer'), { key: 'Escape' });
    expect(document.querySelector('.data-row.is-on')).toBeNull();
  });

  it('keeps the same number element while the pointer moves', () => {
    show('华南最高，为 12,500,745.60 元。');
    const mark = document.querySelector('.data-number')!;
    fireEvent.pointerOver(mark);
    expect(mark.isConnected).toBe(true);
    expect(mark.classList.contains('is-on')).toBe(true);
  });

  it('draws in place of a table that repeats the result, with its titles', () => {
    show('结果：\n\n| 区域 | 销售额（元） |\n|---|---|\n| 华南 | 12,500,745.60 |\n| 华东 | 10,175,923.20 |\n| 西南 | 2,733,722.40 |\n| 华北 | 2,196,787.60 |\n\n以上。');
    expect(screen.getAllByTestId('data-result')).toHaveLength(1);
    expect(document.querySelector('table')).toBeNull();
    expect(within(screen.getByTestId('data-result')).getByText('销售额（元）')).toBeTruthy();
  });

  it('keeps a table that says more than the result, and does not draw it twice', () => {
    show('| 区域 | 销售额 | 点评 |\n|---|---|---|\n| 华南 | 12,500,745.60 | 好 |\n| 华东 | 10,175,923.20 | 好 |\n| 西南 | 2,733,722.40 | 一般 |\n| 华北 | 2,196,787.60 | 一般 |');
    expect(document.querySelector('table')).not.toBeNull();
    expect(screen.queryByTestId('data-result')).toBeNull();
    expect(marks()).toHaveLength(4);
  });

  it('shows nothing extra while the text is arriving, or with an echarts block', () => {
    const { unmount } = show('为 12,500,745.60 元', [call(REGIONS)], true);
    expect(marks()).toEqual([]);
    unmount();
    show('为 12,500,745.60 元\n\n```echarts\n{}\n```');
    expect(screen.queryByTestId('data-result')).toBeNull();
    expect(marks()).toHaveLength(1);
  });

  it('draws only the queries the answer used', () => {
    show('华南为 12,500,745.60 元。', [call('n,m\n7,8'), call(REGIONS), call('产品,数量\n甲,111\n乙,222')]);
    expect(screen.getAllByTestId('data-result')).toHaveLength(1);
    expect(marks()).toEqual([['12,500,745.60', '1:0-1']]);
  });

  it('says so when the result was cut by the row limit', () => {
    show('华南为 12,500,745.60 元。', [call(REGIONS, {}, '已达到行数上限，结果不完整；请缩小范围。')]);
    expect(screen.getByText('shared:data_answer.incomplete 4')).toBeTruthy();
  });
});
