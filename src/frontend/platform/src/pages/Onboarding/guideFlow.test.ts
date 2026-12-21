import { normalizeApiError } from "@bisheng/api-client";
import { describe, expect, it, vi } from "vitest";
import { entryIndex, finishGuide, modelsReady, resumeIndex, STEP_KEYS } from "./guideFlow";
import { changedSettings } from "./useGuideSettings";

const model = (model_type: string, status: number, online = true) => ({ model_type, status, online });

describe("resumeIndex", () => {
    it("opens the stored step, or the first one when it is unknown", () => {
        expect(resumeIndex({ current_step: "security" })).toBe(STEP_KEYS.indexOf("security"));
        expect(resumeIndex({ current_step: null })).toBe(0);
        expect(resumeIndex({ current_step: "removed_step" })).toBe(0);
        expect(resumeIndex(undefined)).toBe(0);
    });
});

describe("entryIndex", () => {
    it("opens the asked step only when the admin can already reach it", () => {
        expect(entryIndex({ status: "completed", current_step: "optional" }, "models")).toBe(STEP_KEYS.indexOf("models"));
        expect(entryIndex({ status: "skipped", current_step: "file_parsing" }, "models")).toBe(STEP_KEYS.indexOf("models"));
        expect(entryIndex({ status: "skipped", current_step: "models" }, "security")).toBe(STEP_KEYS.indexOf("models"));
        expect(entryIndex({ status: "completed", current_step: "optional" }, "nope")).toBe(STEP_KEYS.indexOf("optional"));
        expect(entryIndex({ status: "pending", current_step: null }, null)).toBe(0);
    });
});

describe("modelsReady", () => {
    it("needs one chat model and one embedding model that answered", () => {
        expect(modelsReady([{ models: [model("llm", 0), model("embedding", 0)] }])).toBe(true);
        expect(modelsReady([{ models: [model("llm", 0)] }, { models: [model("embedding", 0)] }])).toBe(true);
        expect(modelsReady([{ models: [model("llm", 0), model("embedding", 1)] }])).toBe(false);
        expect(modelsReady([{ models: [model("llm", 2), model("embedding", 0)] }])).toBe(false);
        expect(modelsReady([{ models: [model("llm", 0, false), model("embedding", 0)] }])).toBe(false);
        expect(modelsReady([])).toBe(false);
    });
});

describe("finishGuide", () => {
    it("marks the guide completed and starts the required checks only", async () => {
        const save = vi.fn().mockResolvedValue(undefined);
        const start = vi.fn().mockResolvedValue({ run_id: 12 });
        await expect(finishGuide({ save, start })).resolves.toBe(12);
        expect(save).toHaveBeenCalledWith({ status: "completed", current_step: "optional" });
        expect(start).toHaveBeenCalledWith([]);
        expect(save.mock.invocationCallOrder[0]).toBeLessThan(start.mock.invocationCallOrder[0]);
    });

    it("returns the running run when one is already in progress (28201)", async () => {
        const busy = normalizeApiError({ status_code: 28201, data: { run_id: 7 } }, { message: "busy" });
        const start = vi.fn().mockRejectedValue(busy);
        await expect(finishGuide({ save: vi.fn().mockResolvedValue(undefined), start })).resolves.toBe(7);
    });

    it("passes other errors on", async () => {
        const failure = normalizeApiError({ status_code: 28202 }, { message: "denied" });
        const start = vi.fn().mockRejectedValue(failure);
        await expect(finishGuide({ save: vi.fn().mockResolvedValue(undefined), start })).rejects.toBe(failure);
    });
});

describe("changedSettings", () => {
    it("keeps only changed values and drops empty secrets", () => {
        const stored = { use_captcha: true, "env.enable_registration": false };
        const draft = { use_captcha: false, "env.enable_registration": false, office_jwt_secret: "" };
        expect(changedSettings(stored, draft, ["office_jwt_secret"])).toEqual({ use_captcha: false });
        expect(changedSettings({}, { office_jwt_secret: "s3cret" }, ["office_jwt_secret"])).toEqual({ office_jwt_secret: "s3cret" });
    });
});
