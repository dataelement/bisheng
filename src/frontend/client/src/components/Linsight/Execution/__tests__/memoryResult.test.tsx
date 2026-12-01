import { fireEvent, render, screen } from "@testing-library/react";
import { likeChatApi } from "~/api/apps";
import { ResultPanel } from "../ResultPanel";

jest.mock("~/api/apps", () => ({ likeChatApi: jest.fn(), disLikeCommentApi: jest.fn() }));
jest.mock("~/components/Chat/MessageFeedbackButtons", () => ({
  MessageFeedbackButtons: ({ onLike }: { onLike: (value: number) => void }) => (
    <button type="button" onClick={() => onLike(1)}>Like</button>
  ),
}));
jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
}));

it("preserves task result feedback without a memory entry", () => {
  const onLikedChange = jest.fn();
  render(
    <ResultPanel messageId="201" allowFeedback onLikedChange={onLikedChange}>
      <p>Task result</p>
    </ResultPanel>,
  );
  expect(screen.queryByRole("button", { name: /memory\./ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Like" }));
  expect(onLikedChange).toHaveBeenCalledWith(1);
  expect(likeChatApi).toHaveBeenCalledWith("201", 1);
});

it("shows the deliverable without feedback on a read-only task result", () => {
  render(<ResultPanel messageId="201"><p>Task result</p></ResultPanel>);
  expect(screen.getByText("Task result")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Like" })).not.toBeInTheDocument();
});
