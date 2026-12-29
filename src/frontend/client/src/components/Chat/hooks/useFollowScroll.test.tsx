import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ChatMessage } from "~/api/chatApi";
import { useFollowScroll } from "./useFollowScroll";

const VIEW = 400;
let height = 1000;
let resized: () => void = () => undefined;

const row = (messageId: string, isCreatedByUser: boolean) => ({ messageId, isCreatedByUser }) as ChatMessage;
const turn = [row("q1", true), row("a1", false)];

function List({ messages = turn, isStreaming = true }: { messages?: ChatMessage[]; isStreaming?: boolean }) {
  const follow = useFollowScroll({ conversationId: "c1", messages, isStreaming });
  return (
    <>
      <div
        data-testid="list"
        ref={(el) => {
          follow.scrollRef.current = el;
          if (!el || Object.getOwnPropertyDescriptor(el, "scrollHeight")) return;
          let top = 0;
          Object.defineProperties(el, {
            scrollHeight: { get: () => height },
            clientHeight: { get: () => VIEW },
            // The browser keeps the position inside the content.
            scrollTop: { get: () => Math.min(top, height - VIEW), set: (v: number) => { top = Math.min(v, height - VIEW); } },
          });
        }}
        onScroll={follow.handleScroll}
        onPointerDownCapture={follow.handleInteraction}
      >
        <div ref={follow.contentRef} data-testid="content" />
      </div>
      {follow.showScrollBtn && <button onClick={follow.scrollToBottom}>end</button>}
    </>
  );
}
const list = () => screen.getByTestId("list");
const scrollBy = (dy: number) => {
  list().scrollTop += dy;
  fireEvent.scroll(list());
};
const grow = (by: number) => act(() => { height += by; resized(); });

beforeEach(() => {
  height = 1000;
  global.ResizeObserver = jest.fn().mockImplementation((callback: () => void) => {
    resized = callback;
    return { observe: jest.fn(), disconnect: jest.fn() };
  });
});

it("opens at the end and follows growth of any size", () => {
  render(<List />);
  expect(list().scrollTop).toBe(600);
  grow(300);
  expect(list().scrollTop).toBe(900);
  grow(5);
  expect(list().scrollTop).toBe(905);
  expect(screen.queryByText("end")).toBeNull();
});

it("keeps the place of a user who scrolled up 20px, also when the row is rendered again", () => {
  const view = render(<List />);
  scrollBy(-20);
  grow(300);
  view.rerender(<List messages={[...turn]} />);
  expect(list().scrollTop).toBe(580);
  fireEvent.click(screen.getByText("end"));
  expect(list().scrollTop).toBe(900);
  expect(screen.queryByText("end")).toBeNull();
  grow(50);
  expect(list().scrollTop).toBe(950);
});

it("follows again once the user is back at the end", () => {
  render(<List />);
  scrollBy(-200);
  scrollBy(100);
  grow(10);
  expect(list().scrollTop).toBe(500);
  scrollBy(1000);
  grow(100);
  expect(list().scrollTop).toBe(710);
});

it("does not take shrinking content for a scroll up", () => {
  render(<List />);
  height -= 200;
  fireEvent.scroll(list());
  grow(400);
  expect(list().scrollTop).toBe(800);
});

it("goes to the end for a new question, not for the stored copy of the same turn", () => {
  const view = render(<List />);
  scrollBy(-300);
  view.rerender(<List messages={[row("101", true), row("102", false)]} isStreaming={false} />);
  expect(list().scrollTop).toBe(300);
  view.rerender(<List messages={[...turn, row("q2", true)]} />);
  expect(list().scrollTop).toBe(600);
});

it("stays put when the user opens a section of a finished answer", () => {
  render(<List isStreaming={false} />);
  fireEvent.pointerDown(screen.getByTestId("content"));
  grow(500);
  expect(list().scrollTop).toBe(600);
  expect(screen.getByText("end")).toBeInTheDocument();
});
