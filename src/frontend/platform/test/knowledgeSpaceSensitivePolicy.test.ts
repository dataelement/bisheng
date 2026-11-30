import { describe, expect, it, vi } from "vitest";
import { updateSensitiveWordPolicyApi, type SensitiveWordPolicy } from "../src/controllers/API/sensitiveWordPolicy";
import request from "../src/controllers/request";
import { formToPolicy, policyToForm } from "../src/pages/BuildPage/bench/KnowledgeSpaceSensitivePolicy";

const policy: SensitiveWordPolicy = {
    tenant_id: 1, business_type: "knowledge_space_file_parse", scope_type: "tenant", scope_id: "",
    enabled: true, words_types: ["builtin", "custom"], custom_words: "Restricted",
    auto_reply: "Contact the reviewer", extra_config: { max_hits: 3, future_option: { keep: true } },
};

describe("knowledge space policy form", () => {
    it("round-trips legacy policies without adding a match mode", () => {
        expect(formToPolicy(policyToForm(policy))).toEqual({
            enabled: true, words_types: ["builtin", "custom"], custom_words: "Restricted",
            auto_reply: "Contact the reviewer", extra_config: { max_hits: 3, future_option: { keep: true } },
        });
    });

    it("loads and edits built-in or custom term overrides without adding blocked words", () => {
        const extra_config = { ...policy.extra_config, word_match_modes: { 市长: "zh_boundary", CAT: "en_token" } };
        const form = policyToForm({ ...policy, extra_config });
        expect([form.zhBoundary, form.enToken]).toEqual(["市长", "CAT"]);
        const result = formToPolicy({ ...form, zhBoundary: "", enToken: " CAT \r\ncat\n__proto__\n" });
        expect(result?.extra_config).toEqual({ ...policy.extra_config, word_match_modes: { CAT: "en_token", ["__proto__"]: "en_token" } });
        expect(result?.custom_words).toBe("Restricted");
        expect(result?.auto_reply).toBe("Contact the reviewer");
        expect(formToPolicy({ ...form, zhBoundary: "", enToken: "" })?.extra_config).toEqual(policy.extra_config);
        expect(extra_config.word_match_modes).toEqual({ 市长: "zh_boundary", CAT: "en_token" });
    });

    it.each([
        { cat: "obsolete", CAT: "en_token" },
        { CAT: "en_token", cat: "obsolete" },
        { cat: "zh_boundary", CAT: "en_token" },
    ])("keeps a historical conflicting term strict on an unchanged save", entries => {
        const extra_config = { ...policy.extra_config, word_match_modes: { ...entries, 市长: "zh_boundary" } };
        const form = policyToForm({ ...policy, extra_config });
        expect([form.zhBoundary, form.enToken]).toEqual(["市长", ""]);
        expect(formToPolicy(form)?.extra_config).toEqual({ ...policy.extra_config, word_match_modes: { 市长: "zh_boundary" } });
    });

    it("keeps distinct valid terms under case-sensitive matching and ignores malformed entries", () => {
        const modes = { cat: "obsolete", CAT: "en_token", " other ": "zh_boundary", "A\nB": "en_token" };
        const extra_config = { case_sensitive: true, word_match_modes: modes };
        const form = policyToForm({ ...policy, extra_config });
        expect(formToPolicy(form)?.extra_config).toEqual({ case_sensitive: true, word_match_modes: { CAT: "en_token" } });
        expect(formToPolicy(policyToForm({ ...policy, extra_config: { word_match_modes: ["en_token"] } }))?.extra_config).toEqual({});
    });

    it("sends literal word keys through the real PUT serializer", async () => {
        const payload = formToPolicy({ ...policyToForm(policy), enToken: "__proto__\nCAT" });
        const adapter = request.defaults.adapter;
        vi.stubGlobal("localStorage", { getItem: () => null });
        let body: string;
        try {
            request.defaults.adapter = async config => {
                expect(config.method).toBe("put");
                expect(config.url).toBe("/api/v1/sensitive-word-policies/knowledge_space_file_parse");
                expect(config.headers.getContentType()).toBe("application/json");
                body = config.data;
                return { status: 200, statusText: "OK", headers: {}, config, data: { status_code: 200, data: true } };
            };
            await updateSensitiveWordPolicyApi(payload!);
            expect(JSON.parse(body)).toEqual({
                enabled: true, words_types: ["builtin", "custom"], custom_words: "Restricted",
                auto_reply: "Contact the reviewer", extra_config: {
                    ...policy.extra_config, word_match_modes: { ["__proto__"]: "en_token", CAT: "en_token" },
                },
            });
        } finally {
            request.defaults.adapter = adapter;
            vi.unstubAllGlobals();
        }
    });

    it("rejects conflicting modes using the saved case policy", () => {
        const form = { ...policyToForm(policy), zhBoundary: "Cat", enToken: "cat" };
        expect(formToPolicy(form)).toBeNull();
        const sensitive = { ...form, extraConfig: { ...form.extraConfig, case_sensitive: true } };
        expect(formToPolicy(sensitive)?.extra_config).toEqual({
            ...sensitive.extraConfig, word_match_modes: { Cat: "zh_boundary", cat: "en_token" },
        });
        expect(formToPolicy({ ...sensitive, enToken: "Cat" })).toBeNull();
    });
});
