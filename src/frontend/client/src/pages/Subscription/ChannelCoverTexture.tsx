import { useMemo } from "react";
import styles from "./ChannelHomePage.module.css";

interface GridPosition {
    column: number;
    row: number;
}

const CLUSTER_SHAPES: [number, number][][] = [
    [[0, 0], [1, 0], [0, 1]],
    [[0, 0], [1, 0], [2, 0]],
    [[0, 0], [0, 1], [0, 2]],
    [[0, 0], [0, 1], [-1, 1]],
];

const GRID_POSITIONS = Array.from({ length: 48 }, (_, index) => ({
    column: index % 8 + 1,
    row: Math.floor(index / 8),
}));

function createCoverRandom(channelId: string) {
    let state = 2166136261;
    for (let index = 0; index < channelId.length; index++) {
        state = Math.imul(state ^ channelId.charCodeAt(index), 16777619) >>> 0;
    }
    return () => {
        state = (state + 0x6d2b79f5) >>> 0;
        let value = Math.imul(state ^ (state >>> 15), state | 1);
        value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
        return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
    };
}

function cellDistance(a: GridPosition, b: GridPosition) {
    return Math.abs(a.column - b.column) + Math.abs(a.row - b.row);
}

export function createChannelCoverCells(channelId: string) {
    const random = createCoverRandom(channelId);
    const integer = (min: number, max: number) => min + Math.floor(random() * (max - min + 1));
    const count = integer(4, 8);
    const mediumCount = integer(1, Math.min(3, count - 2));
    const shape = CLUSTER_SHAPES[integer(0, CLUSTER_SHAPES.length - 1)];
    const anchorColumn = integer(3, 5);
    const anchorRow = integer(0, 2);
    const mirror = integer(0, 1) ? 1 : -1;
    const cluster = shape.slice(0, integer(2, 3)).map(([dx, dy]) => ({
        column: anchorColumn + dx * mirror,
        row: anchorRow + dy,
    }));

    // Sampling one checkerboard parity keeps the cells outside the cluster apart.
    const parity = integer(0, 1);
    const pool = GRID_POSITIONS.filter((cell) => (cell.column + cell.row) % 2 === parity
        && cluster.every((member) => cellDistance(cell, member) > 1));
    const scattered = Array.from({ length: count - cluster.length }, () => pool.splice(integer(0, pool.length - 1), 1)[0]);

    return [...cluster, ...scattered].map((cell, index) => {
        const minimum = index === 0 ? 7 : index <= mediumCount ? 3 : 1;
        return { ...cell, opacity: (minimum + random() * 2) / 100 };
    });
}

export function ChannelCoverTexture({ channelId }: { channelId: string }) {
    const background = useMemo(() => createChannelCoverCells(channelId).map(({ column, row, opacity }) => {
        const alpha = `calc(${opacity.toFixed(4)} + var(--channel-cover-cell-opacity-offset, 0))`;
        const ink = `rgb(var(--channel-cover-cell-color, var(--text-1)) / ${alpha})`;
        return `linear-gradient(${ink}, ${ink}) right calc(${column} * var(--book-grid-size)) top calc(${row} * var(--book-grid-size)) / var(--book-grid-size) var(--book-grid-size) no-repeat`;
    }).join(", "), [channelId]);

    return <span className={styles.coverTexture} style={{ background }} aria-hidden />;
}
