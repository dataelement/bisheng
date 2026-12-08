import { render, screen } from "@testing-library/react";
import CollapsibleTimelineItem from "../CollapsibleTimelineItem";

const renderItem = (collapsible?: boolean) =>
  render(
    <CollapsibleTimelineItem icon={null} label="row" open={false} onToggle={() => {}} collapsible={collapsible}>
      body
    </CollapsibleTimelineItem>,
  );

it("draws the chevron only when the row has a body to reveal", () => {
  const { unmount } = renderItem();
  expect(screen.getByRole("button", { name: "row" }).querySelector("svg")).not.toBeNull();
  unmount();
  renderItem(false);
  expect(screen.getByRole("button", { name: "row" }).querySelector("svg")).toBeNull();
});
