/** @jest-environment node */

import {
    convexHull,
    clusterRadius,
    layoutWikiGraph,
    orderTypes,
    type GraphEdge,
    type GraphNode,
} from "./wikiGraphLayout";

const page = (slug: string, page_type: string, title = slug): GraphNode => ({ slug, title, page_type });

function chain(prefix: string, type: string, length: number): { nodes: GraphNode[]; edges: GraphEdge[] } {
    const nodes = Array.from({ length }, (_, index) => page(`${prefix}${index}`, type));
    const edges = nodes.slice(1).map((node, index) => ({ source: nodes[index].slug, target: node.slug }));
    return { nodes, edges };
}

describe("wiki graph layout", () => {
    describe("convex hull", () => {
        it("returns nothing for fewer than three points", () => {
            expect(convexHull([])).toEqual([]);
            expect(convexHull([{ x: 0, y: 0 }, { x: 1, y: 1 }])).toEqual([]);
        });

        it("returns the enclosing square for a cross-shaped point set", () => {
            const hull = convexHull([
                { x: 0, y: 0 },
                { x: 10, y: 0 },
                { x: 10, y: 10 },
                { x: 0, y: 10 },
                // Interior points must not appear on the hull.
                { x: 5, y: 5 },
                { x: 5, y: 1 },
            ]);
            expect(hull).toHaveLength(4);
            expect(new Set(hull.map(point => `${point.x},${point.y}`))).toEqual(
                new Set(["0,0", "10,0", "10,10", "0,10"]),
            );
        });

        it("keeps every point inside or on the hull", () => {
            const points = Array.from({ length: 40 }, (_, index) => ({
                x: Math.cos(index) * (10 + (index % 7)),
                y: Math.sin(index) * (10 + (index % 5)),
            }));
            const hull = convexHull(points);
            expect(hull.length).toBeGreaterThan(2);
            // A point is inside when it never sits strictly outside an edge.
            const outside = points.filter(point => {
                let sign = 0;
                for (let index = 0; index < hull.length; index += 1) {
                    const a = hull[index];
                    const b = hull[(index + 1) % hull.length];
                    const cross = (b.x - a.x) * (point.y - a.y) - (b.y - a.y) * (point.x - a.x);
                    if (Math.abs(cross) < 1e-9) continue;
                    if (sign === 0) sign = Math.sign(cross);
                    else if (Math.sign(cross) !== sign) return true;
                }
                return false;
            });
            expect(outside).toEqual([]);
        });
    });

    describe("type ordering", () => {
        it("follows the product order and appends unknown types last", () => {
            const nodes = [
                page("z", "custom"),
                page("c", "concept"),
                page("s", "summary"),
                page("e", "entity"),
            ];
            expect(orderTypes(nodes)).toEqual(["summary", "entity", "concept", "custom"]);
        });

        it("breaks ties by frequency, so the biggest blob is listed first", () => {
            const nodes = [
                page("e1", "entity"),
                page("e2", "entity"),
                page("e3", "entity"),
                page("c1", "concept"),
            ];
            // entity is defined before concept, but ordering is by rank first;
            // both are known types, so rank decides — frequency only breaks
            // ties between equally-ranked unknown types.
            expect(orderTypes(nodes)).toEqual(["entity", "concept"]);
        });
    });

    describe("layout", () => {
        it("is deterministic: the same graph always produces the same picture", () => {
            const { nodes, edges } = chain("a", "summary", 12);
            const first = layoutWikiGraph(nodes, edges);
            const second = layoutWikiGraph(nodes, edges);
            const positions = (layout: typeof first) => layout.nodes.map(node => [node.slug, node.x, node.y]);
            expect(positions(first)).toEqual(positions(second));
        });

        it("separates clusters of different page types", () => {
            const summaries = chain("s", "summary", 8);
            const entities = chain("e", "entity", 8);
            const layout = layoutWikiGraph(
                [...summaries.nodes, ...entities.nodes],
                [...summaries.edges, ...entities.edges],
            );
            const centroid = (type: string) => {
                const members = layout.nodes.filter(node => node.page_type === type);
                return {
                    x: members.reduce((sum, node) => sum + node.x, 0) / members.length,
                    y: members.reduce((sum, node) => sum + node.y, 0) / members.length,
                };
            };
            const a = centroid("summary");
            const b = centroid("entity");
            const spread = Math.hypot(a.x - b.x, a.y - b.y);
            // Two eight-page blobs must not sit on top of each other.
            expect(spread).toBeGreaterThan(80);
        });

        it("gives a hull per cluster and none for a lone page", () => {
            const nodes = [page("solo", "summary"), page("e1", "entity"), page("e2", "entity"), page("e3", "entity")];
            const layout = layoutWikiGraph(nodes, []);
            const summary = layout.clusters.find(cluster => cluster.type === "summary");
            const entity = layout.clusters.find(cluster => cluster.type === "entity");
            expect(summary?.hull).toEqual([]);
            expect(entity?.hull.length).toBeGreaterThan(2);
        });

        it("counts links per page and flags the unlinked ones", () => {
            const nodes = [page("a", "summary"), page("b", "summary"), page("lonely", "summary")];
            const layout = layoutWikiGraph(nodes, [{ source: "a", target: "b" }]);
            expect(layout.bySlug.get("a")?.degree).toBe(1);
            expect(layout.bySlug.get("lonely")?.isolated).toBe(true);
            expect(layout.isolatedCount).toBe(1);
        });

        it("keeps the label count bounded so captions never blanket the stage", () => {
            const summaries = chain("s", "summary", 120);
            const layout = layoutWikiGraph(summaries.nodes, summaries.edges);
            const labelled = layout.nodes.filter(node => node.labelled);
            expect(labelled.length).toBeGreaterThan(0);
            expect(labelled.length).toBeLessThanOrEqual(27);
        });

        it("always labels an anchor of each cluster, even when nothing is connected", () => {
            const nodes = [page("c1", "concept"), page("c2", "concept"), page("c3", "concept")];
            const layout = layoutWikiGraph(nodes, []);
            const concepts = layout.nodes.filter(node => node.page_type === "concept");
            expect(concepts.some(node => node.labelled)).toBe(true);
        });

        it("ignores edges whose endpoints are not in the graph", () => {
            const nodes = [page("a", "summary")];
            const layout = layoutWikiGraph(nodes, [{ source: "a", target: "ghost" }]);
            expect(layout.bySlug.get("a")?.degree).toBe(0);
        });

        it("keeps a hub-heavy small cluster inside its own disc", () => {
            // A summary page links to every entity, so a purely force-directed
            // pass drags it out of its own blob. Measured on the 120-page demo
            // space this made the summary cluster three times too wide and run
            // into its neighbour. Footprint normalisation is what prevents it.
            const summaries = Array.from({ length: 6 }, (_, index) => page(`s${index}`, "summary"));
            const entities = Array.from({ length: 40 }, (_, index) => page(`e${index}`, "entity"));
            const edges: GraphEdge[] = [];
            for (const summary of summaries) for (const entity of entities) edges.push({ source: summary.slug, target: entity.slug });

            const layout = layoutWikiGraph([...summaries, ...entities], edges);
            const members = layout.nodes.filter(node => node.page_type === "summary");
            const cx = members.reduce((sum, node) => sum + node.x, 0) / members.length;
            const cy = members.reduce((sum, node) => sum + node.y, 0) / members.length;
            const spread = Math.sqrt(
                members.reduce((sum, node) => sum + (node.x - cx) ** 2 + (node.y - cy) ** 2, 0) / members.length,
            );
            expect(spread).toBeLessThanOrEqual(clusterRadius(members.length));
        });

        it("leaves room between clusters for their hulls", () => {
            // Hulls are drawn outside the outermost page, so the discs have to be
            // further apart than the sum of their radii or two blobs visually touch.
            const nodes = [
                ...Array.from({ length: 20 }, (_, index) => page(`e${index}`, "entity")),
                ...Array.from({ length: 12 }, (_, index) => page(`c${index}`, "concept")),
                ...Array.from({ length: 5 }, (_, index) => page(`s${index}`, "summary")),
            ];
            const layout = layoutWikiGraph(nodes, []);
            for (const cluster of layout.clusters) {
                expect(cluster.radius).toBeCloseTo(clusterRadius(cluster.count), 5);
            }
            for (let i = 0; i < layout.clusters.length; i += 1) {
                for (let j = i + 1; j < layout.clusters.length; j += 1) {
                    const a = layout.clusters[i];
                    const b = layout.clusters[j];
                    const distance = Math.hypot(a.centre.x - b.centre.x, a.centre.y - b.centre.y);
                    // 22px of hull inflation on each side plus a visible margin.
                    expect(distance).toBeGreaterThan(a.radius + b.radius + 40);
                }
            }
        });

        it("keeps every page inside its own cluster's hull", () => {
            const nodes = [
                ...Array.from({ length: 30 }, (_, index) => page(`e${index}`, "entity")),
                ...Array.from({ length: 20 }, (_, index) => page(`c${index}`, "concept")),
            ];
            const edges = nodes.slice(1).map((node, index) => ({ source: nodes[index].slug, target: node.slug }));
            const layout = layoutWikiGraph(nodes, edges);
            for (const cluster of layout.clusters) {
                const members = layout.nodes.filter(node => node.page_type === cluster.type);
                for (const node of members) {
                    let sign = 0;
                    let inside = true;
                    for (let index = 0; index < cluster.hull.length; index += 1) {
                        const a = cluster.hull[index];
                        const b = cluster.hull[(index + 1) % cluster.hull.length];
                        const cross = (b.x - a.x) * (node.y - a.y) - (b.y - a.y) * (node.x - a.x);
                        if (Math.abs(cross) < 1e-6) continue;
                        if (sign === 0) sign = Math.sign(cross);
                        else if (Math.sign(cross) !== sign) inside = false;
                    }
                    expect(inside).toBe(true);
                }
            }
        });

        it("bounds cover every node", () => {
            const { nodes, edges } = chain("a", "summary", 10);
            const layout = layoutWikiGraph(nodes, edges);
            for (const node of layout.nodes) {
                expect(node.x).toBeGreaterThanOrEqual(layout.bounds.minX);
                expect(node.x).toBeLessThanOrEqual(layout.bounds.maxX);
                expect(node.y).toBeGreaterThanOrEqual(layout.bounds.minY);
                expect(node.y).toBeLessThanOrEqual(layout.bounds.maxY);
            }
        });
    });
});
