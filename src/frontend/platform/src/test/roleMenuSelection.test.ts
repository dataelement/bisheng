import { describe, expect, it } from "vitest"

import { normalizeRoleMenuSelection } from "@/pages/SystemPage/components/roleMenuSelection"

describe("normalizeRoleMenuSelection", () => {
  it("maps legacy area aliases to the menu options shown by the editor", () => {
    expect(
      normalizeRoleMenuSelection([
        "frontend",
        "home",
        "apps",
        "backend",
        "build",
        "knowledge",
      ]),
    ).toEqual(["workstation", "home", "apps", "admin", "build", "knowledge"])
  })

  it("drops legacy and unknown API values from the saved UI selection", () => {
    expect(
      normalizeRoleMenuSelection([
        "workstation",
        "home",
        "backend_only_permission",
        "upload_personal_skill_off",
        "system_config",
        "frontend",
      ]),
    ).toEqual(["workstation", "home"])
  })

  it("removes admin permissions when the admin parent is switched off", () => {
    expect(
      normalizeRoleMenuSelection([
        "workstation",
        "home",
        "build",
        "create_app",
        "knowledge",
        "create_knowledge",
      ]),
    ).toEqual(["workstation", "home"])
  })

  it.each(["upload_personal_skill", "linsight_task_mode"])("keeps %s without granting its sibling", (child) => {
    const parent = child === "upload_personal_skill" ? "capabilities" : "home"
    expect(normalizeRoleMenuSelection(["frontend", parent, child])).toEqual(["workstation", parent, child])
  })

  it("removes Home and both nested permissions without the workbench", () => {
    expect(normalizeRoleMenuSelection(["home", "linsight_task_mode", "upload_personal_skill"])).toEqual([])
  })

  it("removes nested permissions when their visible parent option is off", () => {
    expect(
      normalizeRoleMenuSelection([
        "workstation",
        "linsight_task_mode",
        "upload_personal_skill",
        "admin",
        "create_app",
        "create_knowledge",
        "plugin_workbench_cloud",
      ]),
    ).toEqual(["workstation", "admin"])
  })

  it("keeps plugin_workbench independent of build and its cloud sub-toggle attached", () => {
    expect(normalizeRoleMenuSelection(["admin", "plugin_workbench", "plugin_workbench_cloud"])).toEqual([
      "admin",
      "plugin_workbench",
      "plugin_workbench_cloud",
    ])
    expect(normalizeRoleMenuSelection(["admin", "build", "plugin_workbench_cloud"])).toEqual(["admin", "build"])
  })
})
