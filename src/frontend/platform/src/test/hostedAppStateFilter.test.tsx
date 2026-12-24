import { act, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, expect, it, vi } from "vitest"
import { userContext } from "@/contexts/userContext"
import Apps from "@/pages/BuildPage/apps"

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  confirm: vi.fn(),
  i18n: { t: (key: string) => key, loadNamespaces: vi.fn() },
}))

vi.mock("@/controllers/request", () => ({
  default: { get: mocks.get, post: mocks.post },
  handleUiRequest: (handler: unknown) => handler,
  showApiError: vi.fn(),
}))
vi.mock("@/components/bs-ui/alertDialog/useConfirm", () => ({ bsConfirm: mocks.confirm }))
vi.mock("@/components/bs-comp/sheets/AppTempSheet", () => ({ default: () => null }))
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: mocks.i18n }),
}))
vi.mock("@/contexts/userContext", async () => ({
  userContext: (await import("react")).createContext({ user: { role: "user", web_menu: [] } }),
}))
vi.mock("@/contexts/locationContext", async () => ({
  locationContext: (await import("react")).createContext({ appConfig: { appRuntimeEnabled: true } }),
}))
vi.mock("@/components/bs-comp/permission/useResourceActions", () => ({
  useResourceActions: () => ({ actions: {} }),
  useLazyResourceActions: () => ({
    actions: {},
    loading: {},
    errors: {},
    load: vi.fn().mockResolvedValue({ actions: [], hasError: false }),
  }),
  hasResourceAction: () => false,
}))
vi.mock("@/pages/BuildPage/hook", () => ({
  useCreateTemp: () => ({ open: false, flowRef: { current: null }, toggleTempModal: vi.fn() }),
  useQueryLabels: () => ({
    selectLabel: { value: -1 },
    setSelectLabel: vi.fn(),
    filteredOptions: [],
    allOptions: [{ value: -1, label: "All tags" }],
    refetchLabels: vi.fn(),
  }),
}))
vi.mock("@/pages/BuildPage/CreateApp", async () => ({
  default: (await import("react")).forwardRef(() => null),
}))
vi.mock("@/pages/BuildPage/CreateTemp", () => ({ default: () => null }))

beforeEach(() => {
  mocks.get.mockReset().mockResolvedValue({ data: [], page_size: 14, has_more: false, next_cursor: null })
})

function latestQuery() {
  const calls = mocks.get.mock.calls.filter(([url]) => String(url).includes("/workflow/list?"))
  return new URL(calls.at(-1)![0], "http://localhost").searchParams
}

async function selectOption(user: ReturnType<typeof userEvent.setup>, filter: string, option: string) {
  await user.click(screen.getByRole("combobox", { name: filter }))
  await user.click(screen.getByRole("option", { name: option }))
}

it.each([
  ["hostedApp.state.draft", "draft"],
  ["hostedApp.state.online", "online"],
  ["hostedApp.state.pending", "pending_capacity"],
  ["hostedApp.state.stopped", "stopped"],
])("sends the selected hosted state to the list request (%s)", async (label, state) => {
  const user = userEvent.setup()
  render(<MemoryRouter><Apps /></MemoryRouter>)
  await waitFor(() => expect(mocks.get).toHaveBeenCalled())
  await selectOption(user, "build.appTypeFilter", "hostedApp.typeName")
  await selectOption(user, "tenant.statusFilter", label)
  await waitFor(() => expect(latestQuery().get("app_state")).toBe(state))
  expect(latestQuery().get("flow_type")).toBe("35")
  expect(latestQuery().get("managed")).toBe("true")
  expect(latestQuery().has("status")).toBe(false)

  await selectOption(user, "tenant.statusFilter", "build.allAppStatus")
  await waitFor(() => expect(latestQuery().has("app_state")).toBe(false))
})

it("clears the previous state when switching between hosted and workflow types", async () => {
  const user = userEvent.setup()
  render(<MemoryRouter><Apps /></MemoryRouter>)
  await waitFor(() => expect(mocks.get).toHaveBeenCalled())
  await selectOption(user, "build.appTypeFilter", "hostedApp.typeName")
  await selectOption(user, "tenant.statusFilter", "hostedApp.state.stopped")
  await waitFor(() => expect(latestQuery().get("app_state")).toBe("stopped"))

  await selectOption(user, "build.appTypeFilter", "build.workflow")
  expect(latestQuery().get("flow_type")).toBe("10")
  expect(latestQuery().has("app_state")).toBe(false)
  expect(screen.getByRole("combobox", { name: "tenant.statusFilter" })).toHaveTextContent("build.allAppStatus")
  await selectOption(user, "tenant.statusFilter", "build.offline")
  expect(latestQuery().get("status")).toBe("1")

  await selectOption(user, "build.appTypeFilter", "hostedApp.typeName")
  expect(latestQuery().has("status")).toBe(false)
  expect(latestQuery().has("app_state")).toBe(false)
  expect(screen.getByRole("combobox", { name: "tenant.statusFilter" })).toHaveTextContent("build.allAppStatus")
})

it("keeps the copy view out of the menu without creation permission", async () => {
  const user = userEvent.setup()
  render(<MemoryRouter><Apps /></MemoryRouter>)
  await user.click(screen.getByRole("combobox", { name: "build.appTypeFilter" }))
  expect(screen.queryByRole("option", { name: "build.copyableWorkflows" })).not.toBeInTheDocument()
})

it("copies a visible workflow from the sanitized source and restores the managed list", async () => {
  const user = userEvent.setup()
  const data = { nodes: [{ data: { type: "code", code: "print(1)" } }], edges: [] }
  mocks.get.mockImplementation(async (url: string) => {
    if (url === "/api/v1/workflow/copy_source/wf") return { name: "Source", data }
    const rows = url.includes("managed=false") ? [{ id: "wf", flow_type: 10, name: "Source", tags: [], write: false }] : []
    return { data: rows, page_size: 14, has_more: false, next_cursor: null }
  })
  mocks.post.mockResolvedValue({ id: "new" })
  render(<MemoryRouter><userContext.Provider value={{ user: { role: "user", web_menu: ["create_app"] } } as never}>
    <Apps />
  </userContext.Provider></MemoryRouter>)
  await selectOption(user, "build.appTypeFilter", "build.copyableWorkflows")
  await user.click(await screen.findByText("Source"))
  expect(latestQuery().get("flow_type")).toBe("10")
  expect(mocks.post).not.toHaveBeenCalled()
  expect(mocks.confirm).toHaveBeenCalledWith(expect.objectContaining({ desc: "build.copyWorkflowNotice" }))
  await act(async () => { await mocks.confirm.mock.calls[0][0].onOk(vi.fn()) })
  expect(mocks.post).toHaveBeenCalledWith("/api/v1/workflow/create", expect.objectContaining({ data }))
  expect(mocks.get).not.toHaveBeenCalledWith("/api/v1/flows/wf")
  await selectOption(user, "build.appTypeFilter", "build.workflow")
  await waitFor(() => expect(latestQuery().get("managed")).toBe("true"))
})

it.each([
  ["draft", "publish"],
  ["stopped", "publish"],
  ["online", "stop"],
])("toggles an external app directly from %s without approval controls", async (state, action) => {
  const user = userEvent.setup()
  const data = [{ id: "site", name: "Portal", flow_type: 40, tags: [], app_state: state, pending: true,
    allowed_actions: ["edit", "publish", "unpublish"] }]
  mocks.get.mockResolvedValue({ data, page_size: 14, has_more: false, next_cursor: null })
  render(<MemoryRouter><Apps /></MemoryRouter>)
  await selectOption(user, "build.appTypeFilter", "flow:externalApp")
  await waitFor(() => expect(latestQuery().get("flow_type")).toBe("40"))
  const badge = screen.getAllByText("flow:externalApp").find(node => node.closest(".absolute.bottom-0.right-0"))
  expect(badge).toBeTruthy()
  expect(screen.queryByText(/flow:external(Publish|Withdraw|Pending)/)).toBeNull()
  await user.click(await screen.findByRole("switch", { checked: state === "online" }))
  await waitFor(() => expect(mocks.post).toHaveBeenCalledWith(`/api/v1/external-apps/site/${action}`, {}))
  expect(mocks.get).not.toHaveBeenCalledWith("/api/v1/external-apps/site")
})
