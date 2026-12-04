import { createChannelCoverCells } from "./ChannelCoverTexture";

it("keeps each ID's pattern stable while varying the patterns across channels", () => {
    const ids = Array.from({ length: 64 }, (_, index) => `channel-${index}`);
    const patterns = ids.map(createChannelCoverCells);

    expect(ids.map(createChannelCoverCells)).toEqual(patterns);
    expect(new Set(patterns.map((pattern) => pattern.map(({ column, row }) => `${column}:${row}`).join("|"))).size).toBeGreaterThan(50);
    expect(new Set(patterns.map((pattern) => pattern.length))).toEqual(new Set([4, 5, 6, 7, 8]));
});

it("keeps one small cluster and gives cells individual opacities", () => {
    for (let index = 0; index < 128; index++) {
        const cells = createChannelCoverCells(`channel-${index}`);
        const positions = new Set(cells.map(({ column, row }) => `${column}:${row}`));
        const clustered = cells.filter((cell) => cells.some((other) => Math.abs(cell.column - other.column) + Math.abs(cell.row - other.row) === 1));
        const deep = cells.filter(({ opacity }) => opacity >= 0.07 && opacity < 0.09);
        const medium = cells.filter(({ opacity }) => opacity >= 0.03 && opacity < 0.05);
        const pale = cells.filter(({ opacity }) => opacity >= 0.01 && opacity < 0.03);

        expect(positions.size).toBe(cells.length);
        expect(cells.every(({ column, row }) => column >= 1 && column <= 8 && row >= 0 && row <= 5)).toBe(true);
        expect([2, 3]).toContain(clustered.length);
        expect(deep).toHaveLength(1);
        expect([1, 2, 3]).toContain(medium.length);
        expect(pale).toHaveLength(cells.length - deep.length - medium.length);
        expect(pale.length).toBeGreaterThan(0);
    }
});
