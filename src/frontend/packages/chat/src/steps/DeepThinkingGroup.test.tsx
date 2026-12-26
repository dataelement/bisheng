import { cleanup, fireEvent, screen } from '@testing-library/react';
import { renderInHost } from './testHost';
import { DeepThinkingGroup } from "./DeepThinkingGroup";
import { afterEach, expect, it } from 'vitest';

afterEach(cleanup);


const events = [{ type: "thinking" as const, content: "Plan" }];
const toggle = () => screen.getByRole("button", { name: /thinking_/ });

it("opens while running and closes when the answer starts", () => {
  const view = renderInHost(<DeepThinkingGroup events={events} isStreaming />);
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
  view.rerender(<DeepThinkingGroup events={events} isStreaming={false} />);
  expect(toggle().getAttribute("aria-expanded")).toBe("false");
});

it("keeps the state the user chose", () => {
  const view = renderInHost(<DeepThinkingGroup events={events} isStreaming />);
  fireEvent.click(toggle());
  fireEvent.click(toggle());
  view.rerender(<DeepThinkingGroup events={events} isStreaming={false} />);
  expect(toggle().getAttribute("aria-expanded")).toBe("true");
});
