import { fireEvent, render, screen } from "@testing-library/react";
import DeepThinkingGroup from "./DeepThinkingGroup";

jest.mock("~/hooks", () => ({ useLocalize: () => (key: string) => key }));
jest.mock("./ThinkingContent", () => ({ __esModule: true, default: () => null }));
jest.mock("./ToolCallDisplay", () => ({ __esModule: true, default: () => null, MemoryToolStep: () => null }));

const events = [{ type: "thinking" as const, content: "Plan" }];
const toggle = () => screen.getByRole("button");

it("opens while running and closes when the answer starts", () => {
  const view = render(<DeepThinkingGroup events={events} isStreaming />);
  expect(toggle()).toHaveAttribute("aria-expanded", "true");
  view.rerender(<DeepThinkingGroup events={events} isStreaming={false} />);
  expect(toggle()).toHaveAttribute("aria-expanded", "false");
});

it("keeps the state the user chose", () => {
  const view = render(<DeepThinkingGroup events={events} isStreaming />);
  fireEvent.click(toggle());
  fireEvent.click(toggle());
  view.rerender(<DeepThinkingGroup events={events} isStreaming={false} />);
  expect(toggle()).toHaveAttribute("aria-expanded", "true");
});
