import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import FinetunePage from "./FinetunePage";

vi.mock("react-i18next", () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock("./finetune", () => ({ Finetune: ({ leading }: { leading: ReactNode }) => <>{leading}<p>tasks page</p></> }));
vi.mock("@/pages/DataSetPage", () => ({ default: ({ leading }: { leading: ReactNode }) => <>{leading}<p>datasets page</p></> }));
afterEach(cleanup);

const open = (path: string) => render(<MemoryRouter initialEntries={[path]}><FinetunePage /></MemoryRouter>);

it("opens training tasks by default and switches to datasets", () => {
  open("/model/finetune");
  expect(screen.getByText("tasks page")).toBeVisible();
  fireEvent.click(screen.getByText("menu.dataset"));
  expect(screen.getByText("datasets page")).toBeVisible();
});

it("opens datasets from the address the old menu redirects to", () => {
  open("/model/finetune?view=dataset");
  expect(screen.getByText("datasets page")).toBeVisible();
});
