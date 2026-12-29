import { fireEvent, render, screen } from "@testing-library/react";
import { useCitationReferencePanel } from "./useCitationReferencePanel";

const mockViewportWidth = 1200;
jest.mock("~/hooks/useLocalize", () => () => (key: string) => key);
jest.mock("~/hooks/useMediaQuery", () => ({
  __esModule: true,
  default: (query: string) => {
    const width = Number(query.match(/\d+/)?.[0]);
    return query.includes("min-width")
      ? mockViewportWidth >= width
      : mockViewportWidth <= width;
  },
}));
jest.mock("~/utils", () => ({
  cn: (...values: unknown[]) => values.filter(Boolean).join(" "),
}));
jest.mock("./CitationReferencesDrawer", () => ({
  __esModule: true,
  default: ({
    open,
    onOpenChange,
    onDesktopViewChange,
  }: {
    onDesktopViewChange?: (view: "list" | "document-preview") => void;
    open: boolean;
    onOpenChange: (value: boolean) => void;
  }) =>
    open ? (
      <section aria-label="References">
        <button onClick={() => onDesktopViewChange?.("document-preview")}>
          Preview
        </button>
        <button onClick={() => onDesktopViewChange?.("list")}>Back</button>
        <button onClick={() => onOpenChange(false)}>Close references</button>
      </section>
    ) : null,
}));
jest.mock("./CitationDocumentPreviewDrawer", () => ({
  __esModule: true,
  default: () => null,
}));
function Probe({ width }: { width: number }) {
  const panel = useCitationReferencePanel({
    hasMessages: true,
    contentWidth: width,
  });
  return (
    <>
      <button
        onClick={() =>
          panel.onOpenCitationPanel({
            messageId: "1",
            content: "Reference",
            referenceItems: [],
          } as never)
        }
      >
        Open references
      </button>
      {panel.citationPanelElement}
    </>
  );
}
it("undocks for narrow content inside a wide viewport and retains close controls", () => {
  const view = render(<Probe width={1200} />);
  fireEvent.click(screen.getByText("Open references"));
  const initial = screen.getByRole("region", { name: "References" });
  expect(view.container.contains(initial)).toBe(true);
  view.rerender(<Probe width={700} />);
  expect(
    view.container.contains(screen.getByRole("region", { name: "References" })),
  ).toBe(false);
  fireEvent.click(screen.getByText("Close references"));
  expect(screen.queryByRole("region")).toBeNull();
  view.unmount();
  expect(document.querySelector("[data-citation-popover-surface]")).toBeNull();
});

it("resizes only the docked document, reserving space for chat and restoring the list", () => {
  const view = render(<Probe width={1200} />);
  fireEvent.click(screen.getByText("Open references"));
  expect(screen.queryByRole("separator")).toBeNull();
  fireEvent.click(screen.getByText("Preview"));
  const handle = screen.getByRole("separator");
  const panel = handle.parentElement!;
  expect(panel.style.width).toBe("480px");

  handle.setPointerCapture = jest.fn();
  const pointer = (type: string, clientX: number) => {
    const event = new MouseEvent(type, { bubbles: true, clientX });
    fireEvent(handle, Object.assign(event, { pointerId: 1, isPrimary: true }));
  };
  pointer("pointerdown", 720);
  expect(handle.setPointerCapture).toHaveBeenCalledWith(1);
  pointer("pointermove", 600);
  expect(panel.style.width).toBe("600px");
  pointer("pointermove", 1190);
  expect(panel.style.width).toBe("360px");
  pointer("pointermove", 0);
  expect(panel.style.width).toBe("800px");
  pointer("lostpointercapture", 0);
  pointer("pointermove", 800);
  expect(panel.style.width).toBe("800px");

  view.rerender(<Probe width={1024} />);
  expect(panel.style.width).toBe("624px");
  fireEvent.keyDown(handle, { key: "ArrowRight" });
  expect(panel.style.width).toBe("608px");
  fireEvent.click(screen.getByText("Back"));
  expect(screen.queryByRole("separator")).toBeNull();
  expect(panel.style.width).toBe("480px");
  fireEvent.click(screen.getByText("Preview"));
  expect(panel.style.width).toBe("608px");
  fireEvent.doubleClick(screen.getByRole("separator"));
  expect(panel.style.width).toBe("480px");
  view.rerender(<Probe width={900} />);
  expect(screen.getByRole("separator")).toBeInTheDocument();
  view.rerender(<Probe width={860} />);
  expect(screen.queryByRole("separator")).toBeNull();
});
