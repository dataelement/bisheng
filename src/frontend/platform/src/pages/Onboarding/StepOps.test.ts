import { describe, expect, it } from "vitest";
import type { InlineCheckResult } from "@/controllers/API/onboarding";
import { opsText } from "./StepOps";

const row = (id: string, status: InlineCheckResult["status"], extra: Partial<InlineCheckResult> = {}): InlineCheckResult => ({
    id, title: `${id} title`, status, reason: null, fix_hint: null, ops_key: null, ...extra,
});

describe("opsText", () => {
    it("lists only the failures, with config key and fix hint", () => {
        const text = opsText([
            row("INF-004", "fail", { ops_key: "database_url", fix_hint: "Check the database address" }),
            row("INF-005", "pass", { ops_key: "redis_url" }),
            row("INF-003", "skip", { reason: "skipped" }),
            row("IAM-005", "ops", { ops_key: "platform_auth.public_origin" }),
        ]);
        expect(text).toBe("INF-004 INF-004 title\n  database_url\n  Check the database address\nIAM-005 IAM-005 title\n  platform_auth.public_origin");
    });

    it("is empty when nothing failed", () => {
        expect(opsText([row("INF-004", "pass")])).toBe("");
    });
});
