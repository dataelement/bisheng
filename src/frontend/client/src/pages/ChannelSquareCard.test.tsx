import { fireEvent, render, screen } from "@testing-library/react";
import { ChannelSquareCard } from "./ChannelSquareCard";

jest.mock("~/hooks", () => ({ useLocalize: () => (key: string) => key }));

it("places the subscription action in the header and source avatars in the footer", () => {
  render(
    <ChannelSquareCard channelId="channel-1" title="Industry news" description="Recent updates"
      sources={[{ id: "source-1", source_name: "News desk" }]} articleCount={5} subscriberCount={2}
      status="join" />,
  );

  const footer = screen.getByRole("article").querySelector("footer");
  const subscribe = screen.getByRole("button", { name: "subscribe" });
  const source = screen.getByRole("img", { name: "News desk" });
  expect(footer).not.toContainElement(subscribe);
  expect(footer).toContainElement(source);
});

it("keeps the square card preview and subscription actions separate", () => {
  const onPreview = jest.fn();
  const onAction = jest.fn();
  render(
    <ChannelSquareCard channelId="channel-1" title="Industry news" description="Recent updates"
      sources={[]} articleCount={5} subscriberCount={2} status="join" onPreview={onPreview} onAction={onAction} />,
  );

  fireEvent.click(screen.getByRole("button", { name: "subscribe" }));
  expect(onAction).toHaveBeenCalledTimes(1);
  expect(onPreview).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole("button", { name: "Industry news" }));
  expect(onPreview).toHaveBeenCalledTimes(1);
  expect(onAction).toHaveBeenCalledTimes(1);
});
