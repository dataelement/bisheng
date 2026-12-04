import { userContext } from "@/contexts/userContext"
import {
  createPermissionCatalogDraftApi,
  getPermissionCatalogApi,
  publishPermissionCatalogDraftApi,
} from "@/controllers/API/permission"
import { RolesAndPermissions } from "@/pages/SystemPage/components/RolesAndPermissions"
import { fireEvent, render, screen, waitFor, within } from "@/test/test-utils"
import { existsSync, readFileSync } from "node:fs"
import { resolve } from "node:path"
import type { ReactNode } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const childCalls = vi.hoisted(() => ({
  actionBoard: vi.fn(),
  impactDialog: vi.fn(),
  confirm: vi.fn(),
  message: vi.fn(),
}))

vi.mock("@/pages/SystemPage/components/Roles", () => ({
  default: () => <div data-testid="menu-roles">menu-roles</div>,
}))

vi.mock(
  "@/pages/SystemPage/components/permission/ActionLevelBoard",
  () => ({
    ActionLevelBoard: (props: {
      open: boolean
      onCreateDraft: (changes: {
        type: "ASSIGN_ACTION_LEVEL"
        action_code: string
        level: 2
      }[]) => Promise<unknown>
      onReviewImpact: (draft: unknown) => void
    }) => {
      childCalls.actionBoard(props)
      if (!props.open) return null
      return (
        <button
          type="button"
          onClick={async () => {
            const draft = await props.onCreateDraft([
              {
                type: "ASSIGN_ACTION_LEVEL",
                action_code: "edit",
                level: 2,
              },
            ])
            props.onReviewImpact(draft)
          }}
        >
          action-board.create-draft
        </button>
      )
    },
  }),
)

vi.mock("@/components/bs-ui/alertDialog/useConfirm", () => ({
  bsConfirm: (params: { onOk?: (close: () => void) => unknown }) =>
    childCalls.confirm(params),
}))

vi.mock("@/pages/SystemPage/components/permission/ImpactDialog", () => ({
  ImpactDialog: (props: {
    open: boolean
    draft: { draft_id: number } | null
    onPublish: (
      draftId: number,
      payload: {
        expected_current_release_id: number
        idempotency_key: string
        confirmed: true
      },
    ) => Promise<unknown>
  }) => {
    childCalls.impactDialog(props)
    if (!props.open || !props.draft) return null
    return (
      <button
        type="button"
        onClick={() =>
          void props.onPublish(props.draft!.draft_id, {
            expected_current_release_id: 21,
            idempotency_key: "catalog-publish-test",
            confirmed: true,
          })
        }
      >
        impact-dialog.publish
      </button>
    )
  },
}))

vi.mock("@bisheng/ui", async () => {
  const actual = await vi.importActual<typeof import("@bisheng/ui")>("@bisheng/ui")
  return {
    ...actual,
    toast: { ...actual.toast, show: childCalls.message },
  }
})

vi.mock("@/controllers/API/permission", () => ({
  createPermissionCatalogDraftApi: vi.fn(),
  getPermissionCatalogApi: vi.fn(),
  publishPermissionCatalogDraftApi: vi.fn(),
}))

const catalog = {
  id: 21,
  release_key: "release-21",
  version: 21,
  status: "PUBLISHED",
  authorization_model_id: "fga-model-21",
  checksum: "a".repeat(64),
  actions: [
    {
      code: "edit",
      name: "Edit",
      level: 2 as const,
      active: true,
      sort_order: 1,
      resource_types: ["workflow" as const],
    },
  ],
  models: [
    {
      key: "editor",
      name: "Editor",
      kind: "STANDARD" as const,
      config_scope: "PLATFORM" as const,
      derived_level: 2 as const,
      active: true,
      allow_same_level: false,
      action_codes: ["edit"],
      version: 3,
    },
    {
      key: "reviewer",
      name: "Reviewer",
      kind: "CUSTOM" as const,
      config_scope: "PLATFORM" as const,
      derived_level: 2 as const,
      active: true,
      allow_same_level: false,
      action_codes: ["edit"],
      version: 1,
    },
  ],
  published_at: "2026-07-29T12:00:00Z",
}

const draft = {
  draft_id: 31,
  base_release_id: 21,
  impact: {
    checksum: "b".repeat(64),
    resource_count: 4,
    grant_count: 3,
    assignee_count: 2,
    expansion_count: 1,
    revocation_count: 0,
    blockers: [],
    expires_at: "2026-07-29T13:00:00Z",
  },
}

function renderWithUser(
  user: Record<string, unknown>,
  children: ReactNode = <RolesAndPermissions />,
) {
  return render(
    <userContext.Provider value={{ user } as never}>
      {children}
    </userContext.Provider>,
  )
}

function openOperationPermissions() {
  const tab = screen.getByRole("tab", { name: "catalog.permissionConfiguration" })
  fireEvent.mouseDown(tab)
  fireEvent.click(tab)
}

async function getReviewerRow() {
  return screen.findByTestId("permission-model-reviewer")
}

describe("F048 RolesAndPermissions", () => {
  beforeEach(() => {
    vi.clearAllMocks()
    childCalls.confirm.mockImplementation(
      ({ onOk }: { onOk?: (close: () => void) => unknown }) => onOk?.(() => {}),
    )
    vi.mocked(getPermissionCatalogApi).mockResolvedValue(catalog)
    vi.mocked(createPermissionCatalogDraftApi).mockResolvedValue(draft)
    vi.mocked(publishPermissionCatalogDraftApi).mockResolvedValue({
      release_id: 22,
      release_key: "release-22",
      status: "PUBLISHED",
      release_checksum: "c".repeat(64),
    })
  })

  it("shows menu roles plus Catalog configuration only to platform super admins", async () => {
    renderWithUser({ role: "admin", is_global_super: true })

    expect(screen.getByTestId("menu-roles")).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "catalog.roleConfiguration", selected: true })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "catalog.permissionConfiguration" })).toBeInTheDocument()
    expect(screen.getAllByRole("tab")).toHaveLength(2)
    expect(screen.queryByText("system.relationModelSelectTemplate")).toBeNull()
    expect(screen.queryByText("permission_id")).toBeNull()
    await waitFor(() => expect(getPermissionCatalogApi).toHaveBeenCalledTimes(1))
  })

  it("keeps resource Catalog configuration hidden from delegated administrators", () => {
    renderWithUser({ role: "user", is_child_admin: true })

    expect(screen.getByTestId("menu-roles")).toBeInTheDocument()
    expect(screen.queryByRole("tab", { name: "catalog.permissionConfiguration" })).toBeNull()
    expect(getPermissionCatalogApi).not.toHaveBeenCalled()
  })

  it("retires the legacy role-to-resource binding editor and API client", () => {
    expect(
      existsSync(
        resolve(
          process.cwd(),
          "src/pages/SystemPage/components/EditRole.tsx",
        ),
      ),
    ).toBe(false)

    const apiSource = readFileSync(
      resolve(process.cwd(), "src/controllers/API/user.ts"),
      "utf8",
    )
    expect(apiSource).not.toMatch(
      /role_access|get_group_resources|getRolePermissionsApi|updateRolePermissionsApi/,
    )
  })

  it("binds draft impact and publish to the current server release", async () => {
    renderWithUser({ role: "admin", is_global_super: true })
    openOperationPermissions()
    expect(screen.queryByRole("button", { name: "action-board.create-draft" })).toBeNull()
    fireEvent.click(await screen.findByRole("button", { name: "actionLevel.configure" }))
    fireEvent.click(
      screen.getByRole("button", { name: "action-board.create-draft" }),
    )

    await waitFor(() => {
      expect(createPermissionCatalogDraftApi).toHaveBeenCalledWith(
        {
          idempotency_key: expect.stringMatching(/^catalog-draft-/),
          base_release_id: 21,
          changes: [
            {
              type: "ASSIGN_ACTION_LEVEL",
              action_code: "edit",
              level: 2,
            },
          ],
        },
        {},
      )
    })
    fireEvent.click(
      await screen.findByRole("button", { name: "impact-dialog.publish" }),
    )
    await waitFor(() => {
      expect(publishPermissionCatalogDraftApi).toHaveBeenCalledWith(
        31,
        {
          expected_current_release_id: 21,
          idempotency_key: "catalog-publish-test",
          confirmed: true,
        },
        {},
      )
      expect(getPermissionCatalogApi).toHaveBeenCalledTimes(2)
    })
  })

  it("edits the selected server model inline and appends a new draft row", async () => {
    renderWithUser({ role: "admin", is_global_super: true })
    openOperationPermissions()
    const reviewerRow = await getReviewerRow()
    expect(within(reviewerRow).queryByRole("textbox")).toBeNull()
    fireEvent.click(within(reviewerRow).getByRole("button", { name: "model.editNamed" }))
    expect(within(await getReviewerRow()).getByRole("textbox", { name: "model.name" })).toHaveValue("Reviewer")
    expect(within(await getReviewerRow()).getByRole("checkbox", { name: "model.action.edit" })).toBeChecked()
    fireEvent.click(within(await getReviewerRow()).getByRole("button", { name: "impact.cancel" }))

    fireEvent.click(screen.getByRole("button", { name: "model.create" }))
    const newRow = await screen.findByTestId("permission-model-__new_custom_model__")
    expect(within(newRow).getByRole("textbox", { name: "model.name" })).toHaveValue("")
    expect(newRow.previousElementSibling).toBe(await getReviewerRow())
    expect(screen.getByRole("button", { name: "model.create" })).toBeDisabled()
  })

  it("names the blocker when a model cannot be deleted", async () => {
    // 25004 covers several model-state conflicts, so its shared copy says only
    // "state does not allow this". The count is the actionable part: it tells
    // the author how much has to be moved off the model first.
    //
    // The refusal lands on the *draft* leg — the batch is validated as it is
    // drafted, so a fix that only listened to the publish leg never saw it.
    vi.mocked(createPermissionCatalogDraftApi).mockRejectedValueOnce({
      status_code: 25004,
      data: { reason: "referenced_by_grants", reference_count: 3 },
    })

    renderWithUser({ role: "admin", is_global_super: true })
    openOperationPermissions()
    fireEvent.click(within(await getReviewerRow()).getByRole("button", { name: "model.deleteNamed" }))

    await waitFor(() => {
      expect(childCalls.message).toHaveBeenCalledWith({
        type: "error",
        message: "model.deleteBlockedByGrants",
      })
    })
  })

  it.each([
    [{ status_code: 25004, data: { reason: "projection_residual", reference_count: 0 } }, "model.deleteBlockedByResidual"],
    [{ status_code: 25004, data: { exception: "custom model is still referenced by Grants, sources, or live tuples" } }, "model.deleteBlocked"],
  ])("shows the deletion blocker for residual and older server responses", async (error, message) => {
    vi.mocked(createPermissionCatalogDraftApi).mockRejectedValueOnce(error)
    renderWithUser({ role: "admin", is_global_super: true })
    openOperationPermissions()
    fireEvent.click(within(await getReviewerRow()).getByRole("button", { name: "model.deleteNamed" }))
    await waitFor(() => expect(childCalls.message).toHaveBeenCalledWith({ type: "error", message }))
  })

  it("falls back to the plain failure when the server sends no reason", async () => {
    vi.mocked(createPermissionCatalogDraftApi).mockRejectedValueOnce(
      "some other failure",
    )

    renderWithUser({ role: "admin", is_global_super: true })
    openOperationPermissions()
    fireEvent.click(within(await getReviewerRow()).getByRole("button", { name: "model.deleteNamed" }))

    await waitFor(() => {
      expect(childCalls.message).toHaveBeenCalledWith({
        type: "error",
        message: "model.deleteFailed",
      })
    })
  })
})
