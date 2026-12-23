import type { DataQueryLog } from "@/controllers/API/dataSource";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import i18next from "i18next";
import { I18nextProvider, initReactI18next } from "react-i18next";
import { afterEach, expect, it, vi } from "vitest";
import en from "../../../public/locales/en-US/dataSource.json";
import ja from "../../../public/locales/ja/dataSource.json";
import zh from "../../../public/locales/zh-Hans/dataSource.json";
import { QueryLogs } from "./QueryLogs";

const api = vi.hoisted(() => ({ logs: vi.fn() }));
vi.unmock("react-i18next"); // the shared setup returns keys instead of texts
vi.mock("@/controllers/API/dataSource", () => ({ getDataQueryLogsApi: api.logs }));
vi.mock("@/hooks/usePaginationLocale", () => ({ usePaginationLocale: () => undefined }));
afterEach(cleanup);

const log = (id: string, patch: Partial<DataQueryLog>): DataQueryLog => ({
  id, asker_type: "user", asker_name: "u", effective_user_name: "u", app_type: "", app_name: "", sql_text: `SELECT ${id}`,
  rules: [], row_count: 1, duration_ms: 1, status: "success", reason: "", create_time: "2026-12-24T01:56:03", ...patch,
});

// Real locale files: a key that names a group of texts renders an i18next error instead of a label.
it.each([["zh-Hans", zh], ["en-US", en], ["ja", ja]])("names the app column and the workbench modes in %s", async (lng, dataSource) => {
  api.logs.mockResolvedValue({
    data: [log("1", { app_type: "daily_chat" }), log("2", { app_type: "linsight" }), log("3", { app_type: "workflow", app_name: "Sales flow" })],
    total: 3,
  });
  const i18n = i18next.createInstance();
  await i18n.use(initReactI18next).init({ lng, resources: { [lng]: { dataSource } } });
  render(
    <I18nextProvider i18n={i18n}>
      <QueryClientProvider client={new QueryClient()}><QueryLogs sourceId="s1" /></QueryClientProvider>
    </I18nextProvider>,
  );
  expect(await screen.findByRole("columnheader", { name: dataSource.usedIn })).toBeInTheDocument();
  expect(screen.getByText(dataSource.appType.daily_chat)).toBeInTheDocument();
  expect(screen.getByText(dataSource.appType.linsight)).toBeInTheDocument();
  expect(screen.getByText("Sales flow")).toBeInTheDocument();
  fireEvent.click(screen.getByText("SELECT 1"));
  expect(await screen.findByText(dataSource.usedIn, { selector: "dt" })).toBeInTheDocument();
  expect(document.body.textContent).not.toContain("returned an object");
});
