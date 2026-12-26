/** @jest-environment node */

import { shouldShowAiAccessSection } from "./personalTokenEntry";

describe("ai-access settings section visibility", () => {
  it("follows the deployment gate only — tenant off keeps the section for its explanation", () => {
    expect(shouldShowAiAccessSection(true)).toBe(true);
    expect(shouldShowAiAccessSection(false)).toBe(false);
  });
});
