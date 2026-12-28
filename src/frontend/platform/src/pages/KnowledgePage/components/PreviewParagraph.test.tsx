import { act, cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import PreviewParagraph from "./PreviewParagraph";

const editor = vi.hoisted(() => ({
  blur: () => {},
  text: "",
}));

vi.mock("vditor", () => ({
  default: class {
    constructor(_element: HTMLElement, options: { blur: () => void }) {
      editor.blur = options.blur;
    }
    getValue() {
      return editor.text;
    }
    setValue(value: string) {
      editor.text = value;
    }
  },
}));
vi.mock("@/pages/BuildPage/flow/FlowChat/MessageMarkDown", () => ({
  default: () => null,
}));
vi.mock("@bisheng/ui", async (original) => ({
  ...(await original<typeof import("@bisheng/ui")>()),
  notification: { open: vi.fn() },
}));

afterEach(cleanup);

it("restores the latest valid edit on empty blur and accepts the next edit", () => {
  const onChange = vi.fn();
  const paragraph = (text: string) => (
    <PreviewParagraph
      fileId={42}
      fileSuffix="txt"
      previewCount={0}
      edit
      immediateSave
      chunks={[{ chunkIndex: 1, text }]}
      loading={false}
      className=""
      onDel={vi.fn()}
      onChange={onChange}
    />
  );
  const view = render(paragraph("original"));
  const blur = (text: string) =>
    act(() => {
      editor.text = text;
      editor.blur();
    });
  blur("first edit");
  view.rerender(paragraph("first edit"));
  blur(" ");
  expect(editor.text).toBe("first edit");
  blur("second edit");
  expect(onChange.mock.calls).toEqual([
    [1, "first edit"],
    [1, "second edit"],
  ]);
});
