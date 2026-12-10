// A single-tenant deployment must not show the word "tenant" in the guide or the self-check pages.
// The fixed copy lives in two namespaces; the guide's default-models step reuses the system model
// dialog, whose ScopeBanner is the one reused part that names a tenant.

import { describe, expect, it } from "vitest"

import { locationContext } from "@/contexts/locationContext"
import { ScopeBanner } from "@/pages/ModelPage/manage/SystemConfigBanners"
import { render } from "@/test/test-utils"
import enOnboarding from "../../../public/locales/en-US/onboarding.json"
import enSelfcheck from "../../../public/locales/en-US/selfcheck.json"
import jaOnboarding from "../../../public/locales/ja/onboarding.json"
import jaSelfcheck from "../../../public/locales/ja/selfcheck.json"
import zhOnboarding from "../../../public/locales/zh-Hans/onboarding.json"
import zhSelfcheck from "../../../public/locales/zh-Hans/selfcheck.json"

function strings(value: unknown): string[] {
    if (typeof value === "string") return [value]
    if (value && typeof value === "object") return Object.values(value).flatMap(strings)
    return []
}

const LOCALES = [
    { name: "zh-Hans", word: /租户/, files: [zhOnboarding, zhSelfcheck] },
    { name: "en-US", word: /tenant/i, files: [enOnboarding, enSelfcheck] },
    { name: "ja", word: /テナント/, files: [jaOnboarding, jaSelfcheck] },
]

describe("single-tenant copy", () => {
    it.each(LOCALES)("guide and self-check copy in $name never says tenant", ({ word, files }) => {
        const all = files.flatMap(strings)
        expect(all.length).toBeGreaterThan(50)
        expect(all.filter((text) => word.test(text))).toEqual([])
    })

    it("the reused system model dialog shows no tenant banner when multi-tenant is off", () => {
        const { container } = render(
            <locationContext.Provider value={{ appConfig: { multiTenantEnabled: false } } as never}>
                <ScopeBanner isGlobalSuper scopeTenantId={null} rootTenant={{ tenant_name: "Root" } as never} />
            </locationContext.Provider>,
        )
        expect(container.textContent).toBe("")
    })
})
