import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/bs-ui/toast/use-toast", () => ({
    useToast: () => ({ toast: vi.fn() }),
}));

vi.mock("@/controllers/API/sensitiveWordPolicy", () => ({
    getSensitiveWordPolicyApi: vi.fn(async () => ({
        tenant_id: 1,
        business_type: "knowledge_space_file_parse",
        scope_type: "tenant",
        scope_id: "1",
        enabled: true,
        words_types: ["builtin", "custom"],
        custom_words: "市长",
        auto_reply: "blocked",
        extra_config: { max_hits: 1, word_match_modes: { 市长: "zh_boundary", CAT: "en_token" } },
    })),
    updateSensitiveWordPolicyApi: vi.fn(),
}));

import { KnowledgeSpaceSensitivePolicy } from "../src/pages/BuildPage/bench/KnowledgeSpaceSensitivePolicy";

describe("knowledge space sensitive policy page", () => {
    beforeEach(() => {
        vi.stubGlobal("localStorage", { getItem: () => null });
    });

    it("shows the review switch and word lists without match-mode boxes", async () => {
        render(<KnowledgeSpaceSensitivePolicy />);
        expect(await screen.findByText("build.builtinWordList")).toBeInTheDocument();
        expect(screen.getByText("build.contentSecurityReview")).toBeInTheDocument();
        expect(screen.getByText("build.customWordList")).toBeInTheDocument();
        expect(screen.getByPlaceholderText("bench.customWordsNewlinePlaceholder")).toHaveValue("市长");
        expect(screen.queryByText("bench.zhBoundaryWords")).not.toBeInTheDocument();
        expect(screen.queryByText("bench.enTokenWords")).not.toBeInTheDocument();
        expect(document.getElementById("knowledge-zh-boundary")).toBeNull();
        expect(document.getElementById("knowledge-en-token")).toBeNull();
    });
});
