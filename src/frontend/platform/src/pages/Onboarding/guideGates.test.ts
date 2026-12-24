import { describe, expect, it } from "vitest"

import { initialMaxStep, nextBlocked, STEP_KEYS } from "./guideFlow"
import { currentMode } from "./StepCodeExec"

describe("nextBlocked (AC-09..AC-12)", () => {
    it("blocks the models step until a chat and an embedding model answered (AC-09)", () => {
        expect(nextBlocked("models", false)).toBe(true)
        expect(nextBlocked("models", true)).toBe(false)
    })

    it("never blocks default models, file parsing or code execution, even when models are not ready", () => {
        for (const key of ["default_models", "file_parsing", "code_exec"] as const) {
            expect(nextBlocked(key, false)).toBe(false)
        }
    })

    it("has no other gate", () => {
        expect(STEP_KEYS.filter((key) => nextBlocked(key, false))).toEqual(["models"])
    })
})

describe("initialMaxStep", () => {
    it("opens the rail up to the resumed step while the guide is pending or skipped", () => {
        expect(initialMaxStep({ status: "pending", current_step: "file_parsing" })).toBe(STEP_KEYS.indexOf("file_parsing"))
        expect(initialMaxStep({ status: "skipped", current_step: null })).toBe(0)
    })

    it("opens every step on re-entry after completion (AC-40)", () => {
        expect(initialMaxStep({ status: "completed", current_step: "models" })).toBe(STEP_KEYS.length - 1)
    })
})

describe("StepCodeExec currentMode (AC-12)", () => {
    it("reads the stored executor type", () => {
        expect(currentMode('{"type":"e2b"}')).toBe("e2b")
        expect(currentMode('{"type":"lumicage"}')).toBe("lumicage")
        expect(currentMode('{"type":"container","image":"x"}')).toBe("container")
    })

    it("falls back to local when unset or unreadable", () => {
        expect(currentMode(undefined)).toBe("local")
        expect(currentMode("")).toBe("local")
        expect(currentMode("{}")).toBe("local")
        expect(currentMode("not json")).toBe("local")
    })
})
