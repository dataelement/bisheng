import { fireEvent, render, screen, waitFor } from "@testing-library/react";

import { SetupGuideBanner } from "./SubscriptionSetupGuide";

jest.mock("~/hooks", () => ({
  useLocalize: () => (key: string) => key,
}));

const URL = "https://guide.example/setup";

afterEach(() => localStorage.clear());

it("renders nothing without a setup guide link", () => {
  const { container } = render(<SetupGuideBanner url="" />);
  expect(container).toBeEmptyDOMElement();
});

it("stays closed after the admin dismisses it", async () => {
  const { unmount } = render(<SetupGuideBanner url={URL} />);
  expect(screen.getByText("com_subscription.setup_guide_banner")).toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: "com_ui_close" }));
  await waitFor(() => expect(localStorage.getItem("subscription-setup-banner-dismissed")).toBe("1"));
  unmount();

  render(<SetupGuideBanner url={URL} />);
  expect(screen.queryByText("com_subscription.setup_guide_banner")).not.toBeInTheDocument();
});
