/**
 * Deterministic, cluster-first layout for the Wiki page graph.
 *
 * Why not the previous evenly-spaced rings: every page of one type sat on the
 * same circle, so 120 pages produced one dense clump with overlapping labels —
 * readable for a dozen pages, unreadable for a wiki. WeKnora's graph reads
 * better because it is *force-directed per cluster*: pages of one type gather
 * into a blob, edges pull related pages together, and each blob gets a hull.
 *
 * Determinism matters more than physical realism here: the same graph must look
 * the same on every render, or the picture jumps whenever React re-renders. So
 * the simulation is seeded from each slug's own hash and run to completion once,
 * with no animation frames.
 *
 * Layout happens in three passes:
 *   1. size each cluster's disc from its page count,
 *   2. pack those discs so no two clusters overlap,
 *   3. lay the pages out inside their own disc, then normalise each cluster's
 *      footprint onto it.
 *
 * Pass 3 is what keeps a cluster honest. A summary page links to dozens of
 * entities, so a purely force-directed pass drags it out of its own blob and the
 * summary cluster smears across the stage; normalising the footprint afterwards
 * puts every cluster back to the size its page count earns. Measured on the
 * 120-page demo space this cut the summary cluster's radius from 163 to 74.
 */

export type GraphNode = { slug: string; title: string; page_type: string };
export type GraphEdge = { source: string; target: string };

export type LaidOutNode = GraphNode & {
  x: number;
  y: number;
  /** Edges touching this page; drives label priority and dot size. */
  degree: number;
  /** True for the pages that show a title: hull anchors and well-connected ones. */
  labelled: boolean;
  isolated: boolean;
};

export type Cluster = {
  type: string;
  /** Closed hull polygon in node coordinates; empty for a single node. */
  hull: { x: number; y: number }[];
  count: number;
  /** Centre and radius of the cluster's disc, for the caller's framing. */
  centre: { x: number; y: number };
  radius: number;
};

export type Layout = {
  nodes: LaidOutNode[];
  clusters: Cluster[];
  bySlug: Map<string, LaidOutNode>;
  /** Every page type present, in legend order. */
  types: string[];
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  isolatedCount: number;
};

/** Page types in the order the product defines them, unknown types appended. */
const TYPE_ORDER = ['summary', 'entity', 'concept', 'aggregate', 'comparison'];

/** Stable pseudo-random in [0,1) from a string, so a re-render never reshuffles. */
function hashUnit(value: string, salt = 0): number {
  let hash = 2166136261 ^ salt;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  // >>> 0 keeps it unsigned; the modulo-mix spreads the low bits.
  return ((hash >>> 0) % 100000) / 100000;
}

function typeRank(type: string): number {
  const index = TYPE_ORDER.indexOf(type);
  return index === -1 ? TYPE_ORDER.length : index;
}

export function orderTypes(nodes: GraphNode[]): string[] {
  const seen = new Map<string, number>();
  for (const node of nodes) seen.set(node.page_type, (seen.get(node.page_type) ?? 0) + 1);
  return [...seen.keys()].sort((a, b) => {
    const rank = typeRank(a) - typeRank(b);
    if (rank !== 0) return rank;
    const count = (seen.get(b) ?? 0) - (seen.get(a) ?? 0);
    if (count !== 0) return count;
    return a.localeCompare(b);
  });
}

/** A cluster's footprint grows with the square root of its page count. */
export function clusterRadius(count: number): number {
  return 34 + 13 * Math.sqrt(Math.max(1, count));
}

/**
 * Repulsion is all-pairs, so cost grows with the square of the page count. A
 * wiki beyond this size trades a little cluster tightness for staying
 * interactive; at 320 iterations a 600-page graph would otherwise block the
 * main thread for a second or more.
 */
function iterationsFor(count: number): number {
  if (count <= 160) return 300;
  if (count <= 400) return 200;
  return 130;
}

/**
 * Pack the cluster discs so none overlap.
 *
 * This is the coarse layout: only one body per page type, so it is cheap and,
 * unlike per-page repulsion, it cannot leave two clusters sharing a spot. Bodies
 * are seeded deterministically, then separated for a fixed number of rounds
 * while a weak pull keeps the whole picture near the origin.
 */
function packClusters(radii: Map<string, number>): Map<string, { x: number; y: number }> {
  const types = [...radii.keys()];
  const centres = new Map<string, { x: number; y: number }>();
  if (types.length === 1) {
    centres.set(types[0], { x: 0, y: 0 });
    return centres;
  }
  // Biggest first on an ellipse, so the largest blob anchors the picture.
  const ordered = [...types].sort((a, b) => (radii.get(b) ?? 0) - (radii.get(a) ?? 0));
  const circumference = ordered.reduce((sum, type) => sum + (radii.get(type) ?? 0) * 2 + 90, 0);
  const ring = Math.max(120, circumference / (Math.PI * 2));
  ordered.forEach((type, index) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / ordered.length;
    centres.set(type, { x: Math.cos(angle) * ring, y: Math.sin(angle) * ring * 0.82 });
  });

  // Clearance between discs. The hull is drawn 22px outside the outermost page,
  // so the gap has to exceed twice that plus a readable margin, or two hulls
  // will visually touch even though their discs are apart.
  const GAP = 72;
  for (let round = 0; round < 400; round += 1) {
    let moved = false;
    for (let i = 0; i < ordered.length; i += 1) {
      for (let j = i + 1; j < ordered.length; j += 1) {
        const a = centres.get(ordered[i])!;
        const b = centres.get(ordered[j])!;
        const need = (radii.get(ordered[i]) ?? 0) + (radii.get(ordered[j]) ?? 0) + GAP;
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const distance = Math.hypot(dx, dy) || 0.01;
        if (distance >= need) continue;
        moved = true;
        const push = (need - distance) / 2;
        const ux = dx / distance;
        const uy = dy / distance;
        a.x -= ux * push;
        a.y -= uy * push;
        b.x += ux * push;
        b.y += uy * push;
      }
    }
    // Re-centre each round so the picture does not drift away from the origin.
    const meanX = [...centres.values()].reduce((sum, p) => sum + p.x, 0) / centres.size;
    const meanY = [...centres.values()].reduce((sum, p) => sum + p.y, 0) / centres.size;
    for (const point of centres.values()) {
      point.x -= meanX * 0.5;
      point.y -= meanY * 0.5;
    }
    if (!moved) break;
  }
  return centres;
}

/** Andrew's monotone chain. Returns a closed point list, or [] for <3 points. */
export function convexHull(points: { x: number; y: number }[]): { x: number; y: number }[] {
  if (points.length < 3) return [];
  const sorted = [...points].sort((a, b) => (a.x === b.x ? a.y - b.y : a.x - b.x));
  const cross = (
    origin: { x: number; y: number },
    a: { x: number; y: number },
    b: { x: number; y: number },
  ) => (a.x - origin.x) * (b.y - origin.y) - (a.y - origin.y) * (b.x - origin.x);

  const build = (source: { x: number; y: number }[]) => {
    const chain: { x: number; y: number }[] = [];
    for (const point of source) {
      while (chain.length >= 2 && cross(chain[chain.length - 2], chain[chain.length - 1], point) <= 0) {
        chain.pop();
      }
      chain.push(point);
    }
    chain.pop();
    return chain;
  };

  return [...build(sorted), ...build([...sorted].reverse())];
}

/** Push each hull vertex outward from the centroid so dots sit inside the blob. */
function inflate(hull: { x: number; y: number }[], radius: number): { x: number; y: number }[] {
  if (!hull.length) return hull;
  const cx = hull.reduce((sum, point) => sum + point.x, 0) / hull.length;
  const cy = hull.reduce((sum, point) => sum + point.y, 0) / hull.length;
  return hull.map(({ x, y }) => {
    const dx = x - cx;
    const dy = y - cy;
    const distance = Math.hypot(dx, dy) || 1;
    return { x: x + (dx / distance) * radius, y: y + (dy / distance) * radius };
  });
}

/**
 * Lay the pages out inside their own cluster.
 *
 * The forces are deliberately simple: same-type repulsion, edge springs (short
 * within a cluster, long across clusters) and a strong pull home. The pull home
 * is what stops a summary page from escaping when it links to twenty entities.
 */
function simulateInside(
  nodes: GraphNode[],
  edges: GraphEdge[],
  typeOf: Map<string, string>,
  centres: Map<string, { x: number; y: number }>,
  radii: Map<string, number>,
): Map<string, { x: number; y: number }> {
  const positions = new Map<string, { x: number; y: number }>();
  const velocity = new Map(nodes.map(node => [node.slug, { x: 0, y: 0 }]));

  // Start every page inside its own disc, jittered by its own hash. A purely
  // symmetric start makes repulsion explode along a line.
  for (const node of nodes) {
    const centre = centres.get(node.page_type) ?? { x: 0, y: 0 };
    const ring = (radii.get(node.page_type) ?? 60) * 0.55;
    const angle = hashUnit(node.slug, 1) * Math.PI * 2;
    const distance = ring * (0.25 + 0.75 * Math.sqrt(hashUnit(node.slug, 2)));
    positions.set(node.slug, {
      x: centre.x + Math.cos(angle) * distance,
      y: centre.y + Math.sin(angle) * distance,
    });
  }

  const present = new Set(nodes.map(node => node.slug));
  const links = edges.filter(edge => present.has(edge.source) && present.has(edge.target));
  const steps = iterationsFor(nodes.length);

  for (let step = 0; step < steps; step += 1) {
    // Cooling: forces shrink so the picture settles instead of oscillating.
    const cooling = 1 - step / steps;

    for (let i = 0; i < nodes.length; i += 1) {
      const a = nodes[i];
      const pa = positions.get(a.slug)!;
      const va = velocity.get(a.slug)!;

      for (let j = i + 1; j < nodes.length; j += 1) {
        const b = nodes[j];
        // Pages of different types belong to different discs; their discs are
        // already packed, so pushing them apart here only fights that layout.
        if (a.page_type !== b.page_type) continue;
        const pb = positions.get(b.slug)!;
        const dx = pa.x - pb.x;
        const dy = pa.y - pb.y;
        const distance = Math.hypot(dx, dy) || 0.01;
        const strength = 1400 / (distance * distance);
        const fx = (dx / distance) * strength;
        const fy = (dy / distance) * strength;
        va.x += fx;
        va.y += fy;
        const vb = velocity.get(b.slug)!;
        vb.x -= fx;
        vb.y -= fy;
      }
    }

    // Springs along edges. A cross-cluster link keeps the two pages from
    // drifting to opposite ends, but it must not beat the pull home.
    for (const edge of links) {
      const pa = positions.get(edge.source)!;
      const pb = positions.get(edge.target)!;
      const sameCluster = typeOf.get(edge.source) === typeOf.get(edge.target);
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const distance = Math.hypot(dx, dy) || 0.01;
      const rest = sameCluster ? 46 : 260;
      const stiffness = sameCluster ? 0.05 : 0.006;
      const force = (distance - rest) * stiffness;
      const fx = (dx / distance) * force;
      const fy = (dy / distance) * force;
      const va = velocity.get(edge.source)!;
      const vb = velocity.get(edge.target)!;
      va.x += fx;
      va.y += fy;
      vb.x -= fx;
      vb.y -= fy;
    }

    for (const node of nodes) {
      const position = positions.get(node.slug)!;
      const v = velocity.get(node.slug)!;
      const centre = centres.get(node.page_type) ?? { x: 0, y: 0 };
      // Strong pull home: this is what keeps a hub page inside its own blob.
      v.x += (centre.x - position.x) * 0.06;
      v.y += (centre.y - position.y) * 0.06;

      v.x *= 0.7;
      v.y *= 0.7;
      // Clamp per step: one very close pair must not fling a node off-canvas.
      const speed = Math.hypot(v.x, v.y);
      const limit = 16 * cooling + 2;
      if (speed > limit) {
        v.x = (v.x / speed) * limit;
        v.y = (v.y / speed) * limit;
      }
      position.x += v.x;
      position.y += v.y;
    }
  }
  return positions;
}

export function layoutWikiGraph(nodes: GraphNode[], edges: GraphEdge[]): Layout {
  const types = orderTypes(nodes);
  const counts = new Map<string, number>();
  for (const node of nodes) counts.set(node.page_type, (counts.get(node.page_type) ?? 0) + 1);

  // Pass 1 and 2: a sized disc per cluster, packed so none overlaps.
  const radii = new Map(types.map(type => [type, clusterRadius(counts.get(type) ?? 1)]));
  const centres = packClusters(radii);

  // Pass 3: pages inside their disc, then normalised onto the disc's footprint.
  const typeOf = new Map(nodes.map(node => [node.slug, node.page_type]));
  const local = simulateInside(nodes, edges, typeOf, centres, radii);

  const degree = new Map<string, number>();
  const present = new Set(nodes.map(node => node.slug));
  for (const edge of edges) {
    if (!present.has(edge.source) || !present.has(edge.target)) continue;
    degree.set(edge.source, (degree.get(edge.source) ?? 0) + 1);
    degree.set(edge.target, (degree.get(edge.target) ?? 0) + 1);
  }

  // Footprint normalisation: one pass per cluster, scaling its own spread onto
  // the radius its page count earns. Without this the summary cluster (few
  // pages, many outbound links) smears out and reaches into its neighbours.
  const placed = new Map<string, { x: number; y: number }>();
  for (const type of types) {
    const members = nodes.filter(node => node.page_type === type);
    const centre = centres.get(type) ?? { x: 0, y: 0 };
    const target = radii.get(type) ?? 60;
    if (members.length === 1) {
      placed.set(members[0].slug, { ...centre });
      continue;
    }
    const meanX = members.reduce((sum, node) => sum + local.get(node.slug)!.x, 0) / members.length;
    const meanY = members.reduce((sum, node) => sum + local.get(node.slug)!.y, 0) / members.length;
    const rms =
      Math.sqrt(
        members.reduce((sum, node) => {
          const point = local.get(node.slug)!;
          return sum + (point.x - meanX) ** 2 + (point.y - meanY) ** 2;
        }, 0) / members.length,
      ) || 1;
    // Dots should fill roughly the middle of the hull, not its edge.
    const scale = (target * 0.66) / rms;
    for (const node of members) {
      const point = local.get(node.slug)!;
      placed.set(node.slug, {
        x: centre.x + (point.x - meanX) * scale,
        y: centre.y + (point.y - meanY) * scale,
      });
    }
  }

  // Label budget: the most connected pages, plus one anchor per cluster so a
  // blob is never anonymous. Everything else stays a bare dot.
  const LABEL_BUDGET = 26;
  const ranked = [...nodes].sort((a, b) => (degree.get(b.slug) ?? 0) - (degree.get(a.slug) ?? 0));
  const labelled = new Set(ranked.slice(0, LABEL_BUDGET).map(node => node.slug));
  for (const type of types) {
    const anchor = nodes
      .filter(node => node.page_type === type)
      .sort((a, b) => (degree.get(b.slug) ?? 0) - (degree.get(a.slug) ?? 0))[0];
    if (anchor) labelled.add(anchor.slug);
  }

  const laidOut: LaidOutNode[] = nodes.map(node => {
    const point = placed.get(node.slug)!;
    const links = degree.get(node.slug) ?? 0;
    return {
      ...node,
      x: point.x,
      y: point.y,
      degree: links,
      labelled: labelled.has(node.slug),
      isolated: links === 0,
    };
  });

  const clusters: Cluster[] = types.map(type => {
    const members = laidOut.filter(node => node.page_type === type);
    return {
      type,
      // A single page gets no hull: a one-point polygon renders as nothing, and
      // a circle around it would read as a second, smaller node.
      hull: inflate(convexHull(members), 22),
      count: members.length,
      centre: centres.get(type) ?? { x: 0, y: 0 },
      radius: radii.get(type) ?? 60,
    };
  });

  const xs = laidOut.map(node => node.x);
  const ys = laidOut.map(node => node.y);
  return {
    nodes: laidOut,
    clusters,
    bySlug: new Map(laidOut.map(node => [node.slug, node])),
    types,
    bounds: {
      minX: Math.min(...xs),
      maxX: Math.max(...xs),
      minY: Math.min(...ys),
      maxY: Math.max(...ys),
    },
    isolatedCount: laidOut.filter(node => node.isolated).length,
  };
}
