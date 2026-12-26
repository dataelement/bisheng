import { cleanup, fireEvent, screen } from '@testing-library/react';
import { renderInHost } from './testHost';
import type { AgentToolCall } from './types';
import { ToolCallDisplay } from './ToolCallDisplay';
import { toolCallInputText, toolCallOutputText } from './ToolCodeOutput';
import { afterEach, describe, expect, it } from 'vitest';

afterEach(cleanup);


const call = (over: Partial<AgentToolCall> = {}): AgentToolCall => ({
    tool_call_id: 't1',
    tool_name: 'bisheng_code_interpreter',
    tool_type: 'tool',
    args: { python_code: 'print(1 + 1)' },
    results: '2',
    inflight: false,
    ...over,
});

const row = () => screen.getByText('shared:run_steps.state_tool_done').closest('button') as HTMLButtonElement;

describe('generic tool row: clicking the row shows code and output (AC-25)', () => {
    it('opens the code and the output, then collapses', () => {
        renderInHost(<ToolCallDisplay toolCall={call()} />);
        expect(screen.queryByText('print(1 + 1)')).toBeNull();
        expect(row().disabled).toBe(false);
        fireEvent.click(row());
        expect(screen.getByText('shared:run_steps.code')).toBeTruthy();
        expect(screen.getByText('print(1 + 1)')).toBeTruthy();
        expect(screen.getByText('shared:run_steps.output')).toBeTruthy();
        expect(screen.getByText('2')).toBeTruthy();
        fireEvent.click(row());
        expect(screen.queryByText('print(1 + 1)')).toBeNull();
    });
    it('shows all parameters when the call carries no code', () => {
        renderInHost(<ToolCallDisplay toolCall={call({ tool_name: 'weather', args: { city: 'Taipei' }, results: { temp: 21 } })} />);
        fireEvent.click(row());
        expect(screen.getByText('shared:run_steps.params')).toBeTruthy();
        expect(screen.getByText(/"city": "Taipei"/)).toBeTruthy();
        expect(screen.getByText(/"temp": 21/)).toBeTruthy();
    });
    it('has no separate link', () => {
        renderInHost(<ToolCallDisplay toolCall={call()} />);
        expect(screen.getAllByRole('button')).toHaveLength(1);
    });
    it('does not expand while the call runs or when it has nothing to show', () => {
        const { rerender } = renderInHost(<ToolCallDisplay toolCall={call({ inflight: true })} />);
        expect(screen.queryByText('shared:run_steps.code')).toBeNull();
        rerender(<ToolCallDisplay toolCall={call({ args: undefined, results: undefined })} />);
        expect(row().disabled).toBe(true);
    });
    it('a failed call shows its error, not code and output', () => {
        renderInHost(<ToolCallDisplay toolCall={call({ error: 'boom' })} />);
        expect(screen.getByText('boom')).toBeTruthy();
        expect(screen.queryByText('shared:run_steps.code')).toBeNull();
    });
});

describe('text helpers', () => {
    it('prefers the code string over the full parameter object', () => {
        expect(toolCallInputText({ code: 'ls', lang: 'sh' })).toEqual({ text: 'ls', isCode: true });
        expect(toolCallInputText({})).toEqual({ text: '', isCode: false });
        expect(toolCallInputText(undefined)).toEqual({ text: '', isCode: false });
    });
    it('renders any output as text', () => {
        expect(toolCallOutputText(' ok \n')).toBe('ok');
        expect(toolCallOutputText(null)).toBe('');
        expect(toolCallOutputText([1])).toBe('[\n  1\n]');
    });
});

describe("web search without structured source cards", () => {
  it.each([
    "Weather today: sunny",
    JSON.stringify("Weather today: sunny"),
    { response: { answer: "Weather today: sunny" } },
    [{ text: "Weather today: sunny" }],
  ])("can expand the actual output: %j", (results) => {
    renderInHost(
      <ToolCallDisplay
        toolCall={call({
          tool_name: "web_search",
          tool_type: "web",
          args: { query: "Weather today" },
          results,
        })}
      />,
    );
    const button = screen
      .getByText("shared:run_steps.state_web_search_done")
      .closest("button") as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    expect(screen.getByText("shared:run_steps.output")).toBeTruthy();
    expect(screen.getByText(/Weather today: sunny/)).toBeTruthy();
    fireEvent.click(button);
    expect(screen.queryByText("shared:run_steps.output")).toBeNull();
    fireEvent.click(button);
    expect(screen.getByText("shared:run_steps.output")).toBeTruthy();
  });

  it("keeps structured results as website links", () => {
    renderInHost(
      <ToolCallDisplay
        toolCall={call({
          tool_name: "web_search",
          tool_type: "web",
          results: [{ title: "Weather", url: "https://example.com/weather" }],
        })}
      />,
    );
    expect((screen.getByRole("link", { name: "Weather" })).getAttribute("href")).toBe("https://example.com/weather");
    expect(screen.queryByText("shared:run_steps.output")).toBeNull();
  });
});
