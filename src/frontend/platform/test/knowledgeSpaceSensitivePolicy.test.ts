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
    it("round-trips the review fields and drops stored match modes", () => {
        const extra_config = { ...policy.extra_config, word_match_modes: { 市长: "zh_boundary", CAT: "en_token" } };
        const source = { ...policy, extra_config };
        const form = policyToForm(source);
        expect(form.extraConfig).toEqual(policy.extra_config);
        expect(extra_config.word_match_modes).toEqual({ 市长: "zh_boundary", CAT: "en_token" });
        expect(formToPolicy(form)).toEqual({
            enabled: true, words_types: ["builtin", "custom"], custom_words: "Restricted",
            auto_reply: "Contact the reviewer", extra_config: policy.extra_config,
        });
    });

    it("drops a malformed match-mode value and keeps other settings", () => {
        const form = policyToForm({
            ...policy,
            extra_config: { case_sensitive: true, word_match_modes: ["en_token"] },
        });
        expect(formToPolicy(form).extra_config).toEqual({ case_sensitive: true });
    });

    it("sends the policy without match modes", async () => {
        const payload = formToPolicy(policyToForm({
            ...policy,
            extra_config: { ...policy.extra_config, word_match_modes: { CAT: "en_token" } },
        }));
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
            await updateSensitiveWordPolicyApi(payload);
            expect(JSON.parse(body)).toEqual({
                enabled: true, words_types: ["builtin", "custom"], custom_words: "Restricted",
                auto_reply: "Contact the reviewer", extra_config: policy.extra_config,
            });
        } finally {
            request.defaults.adapter = adapter;
            vi.unstubAllGlobals();
        }
    });
});
