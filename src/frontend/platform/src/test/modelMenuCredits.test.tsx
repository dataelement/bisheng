import { render, screen } from "@testing-library/react"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { beforeEach, describe, expect, it, vi } from "vitest"

import { userContext } from "@/contexts/userContext"
import { HeaderMenu } from "@/layout/HeaderMenu"
import { CreditsPage } from "@/pages/ModelPage/credits"

vi.hoisted(() => {
  Object.defineProperty(globalThis, "__APP_ENV__", { configurable: true, value: { BASE_URL: "" } })
})

const billing = vi.hoisted(() => ({ enabled: true }))
vi.mock("@/hooks/useDshBrowserConfig", () => ({
  useDshBrowserConfig: () => ({
    config: {
      management_enabled: true, enabled: true, download_url: null, launch_url: "dsh-desktop://login",
      credit_billing_enabled: billing.enabled,
    },
    failed: false,
  }),
}))
vi.mock("@/pages/ModelPage/credits/CreditConversion", () => ({ CreditConversion: () => <p>conversion</p> }))
vi.mock("@/pages/ModelPage/credits/CreditAllocations", () => ({ CreditAllocations: () => <p>allocations</p> }))

const ADMIN = { user_id: 1, user_name: "admin", role: "admin" }
const CHILD_ADMIN = { user_id: 2, user_name: "child", role: "user", is_child_admin: true }
const MEMBER = { user_id: 3, user_name: "member", role: "user", web_menu: ["model"] }

function renderAt(path: string, user: Record<string, unknown>) {
  const value = {
    user, setUser: vi.fn(), savedComponents: [], addSavedComponent: vi.fn(), checkComponentsName: vi.fn(), delComponent: vi.fn(),
  }
  return render(
    <MemoryRouter initialEntries={[path]}>
      <userContext.Provider value={value}>
        <HeaderMenu />
        <Routes>
          <Route path="/model/credits" element={<CreditsPage />} />
          <Route path="/model/management" element={<p>model-management</p>} />
        </Routes>
      </userContext.Provider>
    </MemoryRouter>,
  )
}

describe("credit settings in the model menu (F030)", () => {
  beforeEach(() => { billing.enabled = true })

  it.each([ADMIN, CHILD_ADMIN])("adds the third switcher item for $user_name (AC-01)", user => {
    renderAt("/model/management", user)
    const items = screen.getAllByRole("radio").map(item => item.textContent)
    expect(items).toEqual(["model.modelManagement", "model.modelFineTune", "dsh.unified.credits"])
  })

  it("opens the credit page with the switcher still shown", () => {
    renderAt("/model/credits", ADMIN)
    expect(screen.getByRole("radio", { name: /dsh.unified.credits/ })).toBeChecked()
    expect(screen.getByText("conversion")).toBeInTheDocument()
    expect(screen.getByText("allocations")).toBeInTheDocument()
  })

  it("hides the item and sends a direct visit back when billing is off (AC-02)", () => {
    billing.enabled = false
    renderAt("/model/credits", ADMIN)
    expect(screen.queryByRole("radio", { name: /dsh.unified.credits/ })).toBeNull()
    expect(screen.getByText("model-management")).toBeInTheDocument()
  })

  it("hides the item from members who are not administrators (AC-03)", () => {
    renderAt("/model/credits", MEMBER)
    expect(screen.queryByText("dsh.unified.credits")).toBeNull()
    expect(screen.getByText("model-management")).toBeInTheDocument()
  })
})
