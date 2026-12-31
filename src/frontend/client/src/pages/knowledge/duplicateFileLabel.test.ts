/** @jest-environment node */
import { duplicateFileLabel } from "./duplicateFileLabel";

describe("duplicateFileLabel", () => {
    it("recovers the stored CP437 sample before shortening and retains the original for verification", () => {
        const stored = "2022σ╣┤Θô╢ΦíîτÉåΦ┤ó.pdf";
        const name = "2022\u5e74\u94f6\u884c\u7406\u8d22.pdf";
        expect(duplicateFileLabel(stored)).toEqual({ label: name, title: name + "\n" + stored });
    });

    it("keeps literal percent sequences and the final extension", () => {
        const stored = "100%20-σ╣┤-123456.xlsx";
        expect(duplicateFileLabel(stored).label).toBe("100%20-\u5e74-1.....xlsx");
    });

    it.each(["78.jpg", "a%20b.pdf", "\u62a5\u544a.pdf", "αβ.pdf", "╣┤.txt", "café.pdf", "σ╣┤\u6708.txt"])(
        "leaves ordinary or ambiguous names intact: %s", (name) => {
            expect(duplicateFileLabel(name)).toEqual({ label: name, title: name });
        },
    );

    it("never splits a surrogate pair at the cutoff", () => {
        expect(duplicateFileLabel("123456789😀x.pdf").label).toBe("123456789😀.....pdf");
    });
});
