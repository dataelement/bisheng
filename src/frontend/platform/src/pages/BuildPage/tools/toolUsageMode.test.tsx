import { toast } from "@bisheng/ui"
import { userContext } from "@/contexts/userContext"
import { getMyResourceActionsApi } from "@/controllers/API/permission"
import { getToolEditDetailApi, getToolsApi, getUsageModesMigratingApi, setToolUsageModeApi } from "@/controllers/API/tools"
import { showApiError } from "@/controllers/request"
import TabTools from "@/pages/BuildPage/tools"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

vi.mock("@/controllers/API/tools", () => ({
  getToolsApi: vi.fn(),
  getToolEditDetailApi: vi.fn(),
  getSandboxConfApi: vi.fn().mockResolvedValue({}),
  setToolUsageModeApi: vi.fn(),
  getUsageModesMigratingApi: vi.fn(),
}))
vi.mock("@/controllers/API/permission", () => ({
  getMyResourcePermissionsApi: vi.fn(),
  getMyResourceActionsApi: vi.fn(),
}))
vi.mock("@/controllers/API/assistant", () => ({ refreshMcpApi: vi.fn() }))
vi.mock("@/hooks/useDshBrowserConfig", () => ({ useDshBrowserConfig: () => ({ config: null }) }))
vi.mock("@/components/LinSight/skill/SkillManagement", () => ({ SkillManagement: () => null }))
vi.mock("@/controllers/request", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/controllers/request")>(),
  showApiError: vi.fn(),
}))
vi.mock("@/components/bs-icons/loading", () => ({ LoadingIcon: () => <span /> }))
vi.mock("@/components/bs-comp/cardComponent", () => ({
  TitleIconBg: ({ children }: { children: ReactNode }) => <span>{children}</span>,
}))
vi.mock("@/pages/BuildPage/tools/EditTool", async () => ({ default: (await import("react")).forwardRef(() => null) }))
vi.mock("@/pages/BuildPage/tools/EditMcp", async () => ({ default: (await import("react")).forwardRef(() => null) }))

const GROUPS = {
  default: [{ id: 1, name: "Web Search", is_preset: 1, usage_mode: "default", usage_mode_editable: true, children: [] }],
  custom: [{ id: 2, name: "API Tool", is_preset: 0, usage_mode: "optional", usage_mode_editable: true, children: [] }],
  mcp: [{ id: 3, name: "MCP Tool", is_preset: 2, usage_mode: "auto", usage_mode_editable: true, children: [] }],
}

function renderPage({ role = "admin", select = null as null | Array<{ id: number }> } = {}) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <userContext.Provider value={{ user: { user_id: 7, role } } as never}>
          <TabTools select={select} onSelect={vi.fn()} />
        </userContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.mocked(getToolsApi).mockImplementation(async (type) => GROUPS[type as keyof typeof GROUPS] ?? [])
  vi.mocked(getUsageModesMigratingApi).mockResolvedValue(false)
})
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  vi.restoreAllMocks()
})

const usageControl = () => screen.findByRole("combobox", { name: "capabilityUsage.ariaLabel" })

it("opens the code executor settings through the self-check menu hooks", async () => {
  const user = userEvent.setup()
  const tool = {
    id: 24,
    // Persisted preset name used by ToolSet, not a translated label.
    // eslint-disable-next-line no-restricted-syntax
    name: "代码执行器",
    is_preset: 1,
    children: [{ id: 42, name: "Code interpreter", tool_key: "bisheng_code_interpreter" }],
  }
  vi.mocked(getToolsApi).mockResolvedValue([tool])
  vi.mocked(getMyResourceActionsApi).mockResolvedValue({ actions: ["edit"] })
  vi.mocked(getToolEditDetailApi).mockResolvedValue({ ...tool, extra: '{"type":"local"}', openapi_schema: null })
  renderPage()
  await user.click(await screen.findByTestId("tool-group-menu-bisheng_code_interpreter"))
  await user.click(await screen.findByTestId("tool-group-settings-bisheng_code_interpreter"))
  expect(await screen.findByTestId("code-exec-mode-local")).toBeVisible()
  expect(getToolEditDetailApi).toHaveBeenCalledWith(tool.id)
})

it("shows one usage control per tool group in all three categories", async () => {
  renderPage()
  expect(await usageControl()).toHaveTextContent("capabilityUsage.default")
  expect(screen.getByText("capabilityUsage.title")).toBeInTheDocument()

  fireEvent.click(screen.getByText("tools.customTools"))
  expect(await usageControl()).toHaveTextContent("capabilityUsage.optional")

  fireEvent.click(screen.getByText("tools.mcpTools"))
  expect(await usageControl()).toHaveTextContent("capabilityUsage.auto")
})

it("saves at once without toggling the row, then confirms", async () => {
  const success = vi.spyOn(toast, "show").mockReturnValue("toast" as never)
  vi.mocked(setToolUsageModeApi).mockResolvedValue({ tool_type_id: 1, usage_mode: "auto", default_checked: 0, auto_enabled: 1 })
  renderPage()
  const select = await usageControl()
  const trigger = screen.getByTestId("tool-group-1")

  fireEvent.click(select)
  fireEvent.click(await screen.findByRole("option", { name: /capabilityUsage\.auto/ }))

  expect(trigger).toHaveAttribute("aria-expanded", "false")
  expect(setToolUsageModeApi).toHaveBeenCalledWith(1, "auto")
  await waitFor(() => expect(success).toHaveBeenCalledWith(expect.objectContaining({ type: "success", message: "capabilityUsage.saved" })))
  expect(select).toHaveTextContent("capabilityUsage.auto")
  expect(select).not.toHaveAttribute("aria-readonly")
})

it("rolls back and reports a failed save", async () => {
  const error = new Error("migrating")
  vi.mocked(setToolUsageModeApi).mockRejectedValue(error)
  renderPage()
  const select = await usageControl()

  fireEvent.click(select)
  fireEvent.click(await screen.findByRole("option", { name: /capabilityUsage\.optional/ }))

  await waitFor(() => expect(showApiError).toHaveBeenCalledWith(error))
  expect(select).toHaveTextContent("capabilityUsage.default")
})

it.each([
  { role: "admin", reason: "capabilityUsage.readOnlyShared" },
  { role: "user", reason: "capabilityUsage.readOnlyNoPermission" },
])("shows a read-only control to $role with its reason", async ({ role, reason }) => {
  vi.mocked(getToolsApi).mockResolvedValue([{ ...GROUPS.default[0], usage_mode_editable: false }])
  const user = userEvent.setup()
  renderPage({ role })
  const select = await usageControl()

  expect(select).toHaveAttribute("aria-readonly", "true")
  await user.hover(select)
  expect((await screen.findAllByText(reason)).length).toBeGreaterThan(0)
  fireEvent.click(select)
  expect(screen.queryByRole("option")).toBeNull()
})

it("treats a row without the editable flag as read-only", async () => {
  vi.mocked(getToolsApi).mockResolvedValue([{ id: 1, name: "Legacy", is_preset: 1, default_checked: 1, children: [] }])
  renderPage()
  const select = await usageControl()
  expect(select).toHaveAttribute("aria-readonly", "true")
  expect(select).toHaveTextContent("capabilityUsage.default")
})

it("shows the migration notice while the upgrade migration is unfinished", async () => {
  vi.mocked(getUsageModesMigratingApi).mockResolvedValue(true)
  renderPage()
  expect(await screen.findByText("capabilityUsage.migrating")).toBeInTheDocument()
})

it("leaves the assistant tool drawer without usage controls", async () => {
  renderPage({ select: [] })
  const list = await screen.findByTestId("tool-list")
  await within(list).findByText("categories.Web Search.name")
  expect(screen.queryByRole("combobox", { name: "capabilityUsage.ariaLabel" })).toBeNull()
  expect(screen.queryByText("capabilityUsage.title")).toBeNull()
  expect(getUsageModesMigratingApi).not.toHaveBeenCalled()
})
