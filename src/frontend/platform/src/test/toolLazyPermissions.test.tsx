import { userContext } from "@/contexts/userContext"
import {
  getGrantablePermissionModelsApi,
  getMyResourcePermissionsApi,
  getResourcePermissionContextApi,
  getResourcePermissionGrantsApi,
  mutateResourceGrantsApi,
} from "@/controllers/API/permission"
import { getToolsApi } from "@/controllers/API/tools"
import TabTools from "@/pages/BuildPage/tools"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactNode } from "react"
import { MemoryRouter } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("@/controllers/API/tools", () => ({
  getToolsApi: vi.fn(),
  getUsageModesMigratingApi: vi.fn(async () => false),
  setToolUsageModeApi: vi.fn(),
}))

vi.mock("@/controllers/API/permission", () => ({
  getGrantablePermissionModelsApi: vi.fn(),
  getMyResourcePermissionsApi: vi.fn(),
  getResourcePermissionContextApi: vi.fn(),
  getResourcePermissionGrantsApi: vi.fn(),
  mutateResourceGrantsApi: vi.fn(),
}))

vi.mock("@/controllers/API/assistant", () => ({
  refreshMcpApi: vi.fn(),
}))

vi.mock("@/hooks/useDshBrowserConfig", () => ({
  useDshBrowserConfig: () => ({ config: null }),
}))

vi.mock("@/components/LinSight/skill/SkillManagement", () => ({
  SkillManagement: () => null,
}))

vi.mock("@/controllers/request", async (importOriginal) => ({
  ...await importOriginal<typeof import('@/controllers/request')>(),
  captureAndAlertRequestErrorHoc: (promise: Promise<unknown>) => promise,
}))

vi.mock("@/components/bs-icons", () => ({
  LoadIcon: () => <span data-testid="load-icon" />,
}))

vi.mock("@/components/bs-icons/loading", () => ({
  LoadingIcon: () => <span data-testid="loading-icon" />,
}))

vi.mock("@/components/bs-icons/setting", () => ({
  SettingIcon: () => <span data-testid="setting-icon" />,
}))

vi.mock("@/components/bs-icons/tool", () => ({
  ToolIcon: () => <span data-testid="tool-icon" />,
}))

vi.mock("@/components/bs-comp/cardComponent", () => ({
  TitleIconBg: ({ children }: { children: ReactNode }) => <span>{children}</span>,
}))

vi.mock("@/components/bs-ui/accordion", () => ({
  Accordion: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  AccordionContent: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  AccordionItem: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  AccordionTrigger: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}))









vi.mock("@/pages/BuildPage/tools/EditTool", async () => {
  const React = await import("react")
  return {
    default: React.forwardRef(() => null),
  }
})

vi.mock("@/pages/BuildPage/tools/EditMcp", async () => {
  const React = await import("react")
  return {
    default: React.forwardRef(() => null),
  }
})

vi.mock("@/pages/BuildPage/tools/ToolSet", async () => {
  const React = await import("react")
  return {
    default: React.forwardRef(() => null),
  }
})

function renderToolPage(userId = 7, isGlobalSuper = false) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <userContext.Provider value={{
          user: { user_id: userId, role: "user", is_global_super: isGlobalSuper },
          setUser: vi.fn(),
          savedComponents: [],
          addSavedComponent: vi.fn(),
          checkComponentsName: vi.fn(),
          delComponent: vi.fn(),
        } as never}
        >
          <TabTools onSelect={vi.fn()} />
        </userContext.Provider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

it("keeps the tool keyword and filtered results after switching to skills and back", async () => {
  vi.mocked(getToolsApi).mockResolvedValue([
    { id: 80, name: "Web Search", description: "", is_preset: 1, children: [] },
    { id: 81, name: "Calculator", description: "", is_preset: 1, children: [] },
  ])
  const user = userEvent.setup()
  renderToolPage(7, true)
  const otherTool = "categories.Calculator.name"
  await screen.findByText(otherTool)

  await user.type(screen.getByRole("searchbox"), "Web Search")
  expect(screen.queryByText(otherTool)).not.toBeInTheDocument()

  await user.click(screen.getByRole("button", { name: "tools.skills" }))
  expect(screen.queryByRole("searchbox")).not.toBeInTheDocument()
  await user.click(screen.getByText("tools.builtinTools"))

  expect(await screen.findByText("categories.Web Search.name")).toBeInTheDocument()
  const search = screen.getByRole("searchbox")
  expect(search).toHaveValue("Web Search")
  expect(screen.queryByText(otherTool)).not.toBeInTheDocument()

  await user.clear(search)
  expect(await screen.findByText(otherTool)).toBeInTheDocument()
})

describe("tool list lazy permissions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.mocked(getToolsApi).mockImplementation(async (type) => {
      if (type === "custom") {
        return [{
          id: 10,
          name: "API Tool",
          description: "Custom API",
          is_preset: 0,
          children: [],
        }]
      }
      return []
    })
    vi.mocked(getMyResourcePermissionsApi).mockResolvedValue({
      mode: "CUSTOM",
      actions: ["edit"],
      sources: [],
      roster_complete: false,
    })
  })

  it("loads tool actions only after hovering a tool item", async () => {
    renderToolPage()

    fireEvent.click(screen.getByText("tools.customTools"))
    await screen.findByText("API Tool")

    expect(getMyResourcePermissionsApi).not.toHaveBeenCalled()
    expect(screen.queryByLabelText("edit")).toBeNull()

    const row = screen.getByText("API Tool").closest(".group")
    expect(row).not.toBeNull()
    fireEvent.mouseEnter(row as Element)

    await waitFor(() => {
      expect(getMyResourcePermissionsApi).toHaveBeenCalledWith("tool", "10")
      expect(screen.getByLabelText("edit")).toBeInTheDocument()
    })
  })

  it.each([
    { userId: 101, actions: ["visible", "edit", "manage_permission"], expected: true, superAdmin: false },
    { userId: 102, actions: ["edit"], expected: true, superAdmin: false },
    { userId: 103, actions: ["visible"], expected: false, superAdmin: false },
    { userId: 104, actions: ["manage_permission"], expected: false, superAdmin: true },
  ])("uses the preset's edit action for user $userId", async ({ userId, actions, expected, superAdmin }) => {
    vi.mocked(getToolsApi).mockResolvedValue([{
      id: 30, name: "Preset Image", is_preset: 1,
      children: [{ id: 31, name: "Generate", tool_key: "image_generation" }],
    }])
    vi.mocked(getMyResourcePermissionsApi).mockResolvedValue({
      mode: "CUSTOM", actions, sources: [], roster_complete: false,
    })
    renderToolPage(userId, superAdmin)
    const name = await screen.findByText("categories.Preset Image.name")
    expect(screen.queryByLabelText("edit")).toBeNull()
    fireEvent.mouseEnter(name.closest(".group") as Element)
    await waitFor(() => expect(getMyResourcePermissionsApi).toHaveBeenCalledWith("tool", "30"))
    if (expected) {
      expect(await screen.findByLabelText("edit")).toBeInTheDocument()
    } else {
      await waitFor(() => expect(screen.queryByLabelText("edit")).toBeNull())
    }
  })

  it("keeps a custom tool with a preset name on its own editor", async () => {
    vi.mocked(getToolsApi).mockImplementation(async (type) => type === "custom" ? [{
      id: 40, name: "Firecrawl", is_preset: 0, children: [],
    }] : [])
    renderToolPage(105)
    fireEvent.click(screen.getByText("tools.customTools"))
    const name = await screen.findByText("Firecrawl")
    fireEvent.mouseEnter(name.closest(".group") as Element)
    await screen.findByLabelText("edit")
    expect(screen.getAllByLabelText("edit")).toHaveLength(1)
  })

  it("dismisses the grant dropdown on a blank click inside the tool permission dialog", async () => {
    const viewer = { key: "viewer", name: "Viewer", level: 1 as const, active: true }
    vi.mocked(getMyResourcePermissionsApi).mockResolvedValue({
      mode: "CUSTOM", actions: ["manage_permission"], sources: [], roster_complete: false,
    })
    vi.mocked(getResourcePermissionContextApi).mockResolvedValue({
      mode: "CUSTOM",
      parent_type: null,
      parent_id: null,
      resource_version: 1,
      catalog_release_id: 1,
      projection_state: "READY",
      can_manage_permission: true,
    })
    vi.mocked(getGrantablePermissionModelsApi).mockResolvedValue([
      viewer, { key: "editor", name: "Editor", level: 2, active: true },
    ])
    vi.mocked(getResourcePermissionGrantsApi).mockResolvedValue({
      data: [{
        assignee_id: "42",
        assignee_version: 1,
        subject: { type: "user", id: "7", name: "Member" },
        model: viewer,
        source: { type: "DIRECT", include_children: false },
        scope: "LOCAL",
        inherited_from: null,
        protected: false,
        editable: true,
      }],
      page_size: 50,
      has_more: false,
      next_cursor: null,
    })
    const user = userEvent.setup()
    renderToolPage(8)

    await user.click(screen.getByText("tools.customTools"))
    const toolName = await screen.findByText("API Tool")
    await user.hover(toolName)
    const permissionIcon = await waitFor(() => {
      const icon = toolName.closest(".group")?.querySelector("svg.lucide-shield")
      if (!icon) throw new Error("Tool permission action is not available")
      return icon
    })
    await user.click(permissionIcon)
    const dialog = await screen.findByRole("dialog", { name: "dialog.title - API Tool" })
    const grant = await screen.findByRole("combobox", { name: "grant.model.42" })
    await user.click(grant)
    expect(grant).toHaveAttribute("aria-expanded", "true")

    await user.click(dialog)

    await waitFor(() => expect(grant).toHaveAttribute("aria-expanded", "false"))
    expect(dialog).toBeInTheDocument()
    expect(mutateResourceGrantsApi).not.toHaveBeenCalled()
  })

  it("renders permission and setting actions immediately when the list returns actions inline", async () => {
    vi.mocked(getToolsApi).mockImplementation(async (type) => {
      if (type === "custom") {
        return [{
          id: 55,
          name: "Preloaded API Tool",
          description: "Ready immediately",
          is_preset: 0,
          actions: ["edit", "manage_permission"],
          children: [],
        }]
      }
      return []
    })

    renderToolPage(201)

    fireEvent.click(screen.getByText("tools.customTools"))
    const toolName = await screen.findByText("Preloaded API Tool")
    const group = toolName.closest(".group") as Element
    expect(group).not.toBeNull()
    expect(group.className).toContain("flex-1")
    expect(group.className).toContain("w-full")
    expect(screen.getByLabelText("edit")).toBeInTheDocument()
    expect(group.querySelector("svg.lucide-shield")).not.toBeNull()

    fireEvent.mouseEnter(group)
    expect(getMyResourcePermissionsApi).not.toHaveBeenCalled()
  })

  it("shows loading state during fallback hover fetch when list actions are absent", async () => {
    let resolvePermissions: (value: {
      mode: string
      actions: string[]
      sources: unknown[]
      roster_complete: boolean
    }) => void = () => undefined
    vi.mocked(getMyResourcePermissionsApi).mockReturnValue(
      new Promise((resolve) => {
        resolvePermissions = resolve
      }) as never,
    )

    renderToolPage(202)
    fireEvent.click(screen.getByText("tools.customTools"))
    const toolName = await screen.findByText("API Tool")
    fireEvent.mouseEnter(toolName.closest(".group") as Element)

    expect(await screen.findByLabelText("loading-permissions")).toBeInTheDocument()
    resolvePermissions({
      mode: "CUSTOM",
      actions: ["edit", "manage_permission"],
      sources: [],
      roster_complete: false,
    })

    await waitFor(() => {
      expect(screen.queryByLabelText("loading-permissions")).toBeNull()
      expect(screen.getByLabelText("edit")).toBeInTheDocument()
    })
  })
})
