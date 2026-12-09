/**
 * T091 — the entry QR code on the publish tab.
 *
 * The contract is byte-for-byte equality: whatever the QR code encodes is
 * exactly what "copy link" copies and "open" follows, using the current
 * browser origin rather than the configured backend host. `qrcode.react` is
 * mocked so the encoded value is readable off the DOM instead of by decoding
 * an SVG.
 */
import type { HostedAppDetail } from "@/controllers/API/hostedApp"
import { fireEvent, render, screen } from "@/test/test-utils"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { PublishTab } from "./PublishTab"

const copyText = vi.fn()
vi.mock("@/utils", () => ({
  copyText: (...args: unknown[]) => copyText(...args),
}))

vi.mock("@/components/bs-ui/toast/use-toast", () => ({
  toast: vi.fn(),
}))

vi.mock("../../useHostedAppActions", () => ({
  useHostedAppActions: () => ({
    stopApp: vi.fn(),
    resumeApp: vi.fn(),
    manualPublishApp: vi.fn(),
  }),
}))

const transitionMarketWorkbench = vi.fn()
vi.mock("@/controllers/API/dshWorkbenches", () => ({
  transitionMarketWorkbench: (...args: unknown[]) => transitionMarketWorkbench(...args),
}))
vi.mock("qrcode.react", () => ({
  QRCodeSVG: (props: { value: string; size?: number }) => (
    <svg data-testid="qr-svg" data-value={props.value} width={props.size} />
  ),
}))

const ENTRY_URL = "https://bisheng.example.com/apps/demo-slug/"
const browserEntryUrl = () => `${window.location.origin}/apps/demo-slug/`

function buildApp(overrides: Partial<HostedAppDetail> = {}): HostedAppDetail {
  return {
    app_id: "app-1",
    slug: "demo-slug",
    name: "Demo",
    description: null,
    logo: null,
    state: "online",
    owner_user_id: 1,
    tenant_id: 1,
    current_version_id: "v1",
    pending_version_id: null,
    entry_url: ENTRY_URL,
    create_time: null,
    update_time: null,
    ...overrides,
  }
}

describe("PublishTab entry QR code", () => {
  beforeEach(() => {
    copyText.mockReset()
    copyText.mockResolvedValue(undefined)
  })
  afterEach(() => vi.unstubAllGlobals())

  it("encodes exactly the address the copy button copies", async () => {
    render(<PublishTab app={buildApp()} instance={null} onChanged={() => {}} />)

    const qr = screen.getByTestId("qr-svg")
    expect(qr.getAttribute("data-value")).toBe(browserEntryUrl())
    expect(screen.getByText(browserEntryUrl())).toBeInTheDocument()
    expect(
      screen.getByRole("link", { name: "hostedApp.publish.open" }),
    ).toHaveAttribute("href", browserEntryUrl())
    expect(screen.queryByText(ENTRY_URL)).toBeNull()

    fireEvent.click(screen.getByText("hostedApp.publish.copy"))
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledTimes(1))
    expect(copyText).toHaveBeenCalledWith(browserEntryUrl())
    expect(screen.getByText("hostedApp.publish.qrLabel")).toBeInTheDocument()
  })

  it("keeps the QR code and the link on the same visibility rule when offline", () => {
    render(
      <PublishTab
        app={buildApp({ state: "stopped" })}
        instance={null}
        onChanged={() => {}}
      />,
    )

    // The link is still rendered for a stopped app, so the code is too; the
    // "not running" hint covers both.
    expect(screen.getByTestId("qr-svg").getAttribute("data-value")).toBe(
      browserEntryUrl(),
    )
    expect(screen.getByText(browserEntryUrl())).toBeInTheDocument()
    expect(
      screen.getByText("hostedApp.publish.entryInactive"),
    ).toBeInTheDocument()
  })

  it("keeps the browser deployment prefix and accepts a relative backend entry", () => {
    vi.stubGlobal("__APP_ENV__", { BASE_URL: "/custom" })
    render(
      <PublishTab
        app={buildApp({ entry_url: "/apps/demo-slug" })}
        instance={null}
        onChanged={() => {}}
      />,
    )

    const expected = `${window.location.origin}/custom/apps/demo-slug/`
    expect(screen.getByTestId("qr-svg")).toHaveAttribute("data-value", expected)
    expect(
      screen.getByRole("link", { name: "hostedApp.publish.open" }),
    ).toHaveAttribute("href", expected)
  })

  it("renders no QR code when the backend sent no entry address", () => {
    render(
      <PublishTab
        app={buildApp({ entry_url: "" })}
        instance={null}
        onChanged={() => {}}
      />,
    )

    expect(screen.queryByTestId("qr-svg")).toBeNull()
    expect(screen.queryByTestId("hosted-app-entry-qr")).toBeNull()
  })
})


describe("PublishTab for a cloud workbench (F007)", () => {
  const workbench = {
    id: "w".repeat(32), revision: 4, package_name: "dsh-notes", workbench_key: "example/notes", legacy_id: null,
    identity_kind: "repository" as const, display_name: "Notes", current_version: { id: "v", version: "1.0.0" },
    source: "cloud" as const, publisher_user_id: 30, publisher_name: "zhangsan", disabled: false,
    review_state: "approved" as const, updated_at: "2026-11-27T00:00:00",
  }

  beforeEach(() => {
    transitionMarketWorkbench.mockReset()
    transitionMarketWorkbench.mockResolvedValue({ ...workbench, disabled: true, revision: 5 })
  })

  it("hides the QR code and the open link and disables through the enterprise workbench", async () => {
    const onChanged = vi.fn()
    render(
      <PublishTab
        app={buildApp({ allowed_actions: ["edit", "unpublish", "publish"], kind: "workbench" })}
        instance={null}
        onChanged={onChanged}
        cloudWorkbench={{ tenant: 2, workbench, onChanged: () => {} }}
      />,
    )
    expect(screen.queryByTestId("qr-svg")).toBeNull()
    expect(screen.queryByText("hostedApp.publish.open")).toBeNull()
    expect(screen.queryByText("hostedApp.publish.stop")).toBeNull()
    expect(screen.getByText("hostedApp.cloudWorkbench.entryNote")).toBeInTheDocument()
    fireEvent.click(screen.getByText("hostedApp.cloudWorkbench.disable"))
    await screen.findByText("hostedApp.cloudWorkbench.disable")
    expect(transitionMarketWorkbench).toHaveBeenCalledWith(workbench.id, 4, "disable", 2)
    await vi.waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it("offers enable for a disabled workbench and nothing without the action", () => {
    const { unmount } = render(
      <PublishTab
        app={buildApp({ allowed_actions: ["edit", "publish"], kind: "workbench", state: "stopped" })}
        instance={null}
        onChanged={() => {}}
        cloudWorkbench={{ tenant: 2, workbench: { ...workbench, disabled: true }, onChanged: () => {} }}
      />,
    )
    expect(screen.getByText("hostedApp.cloudWorkbench.enable")).toBeInTheDocument()
    unmount()
    render(
      <PublishTab
        app={buildApp({ allowed_actions: ["edit"], kind: "workbench" })}
        instance={null}
        onChanged={() => {}}
        cloudWorkbench={{ tenant: 2, workbench, onChanged: () => {} }}
      />,
    )
    expect(screen.queryByText("hostedApp.cloudWorkbench.disable")).toBeNull()
    expect(screen.queryByText("hostedApp.cloudWorkbench.enable")).toBeNull()
  })
})
