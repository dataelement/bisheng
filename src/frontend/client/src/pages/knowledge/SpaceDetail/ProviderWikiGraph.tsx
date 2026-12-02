import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { WikiGraph } from '~/api/knowledgeProviderWiki';
import { useLocalize } from '~/hooks';
import { canExpand } from './wikiGraphMerge';
import { layoutWikiGraph, type LaidOutNode } from './wikiGraphLayout';

/**
 * Wiki page graph, laid out the way WeKnora draws it: pages of one type gather
 * into a labelled blob with a hull around it, connected pages pull together, and
 * only the well-connected pages carry a caption.
 *
 * The alternative (one evenly spaced ring per page type, which is what this used
 * to be) degenerates as soon as a space has more than a dozen pages of a type:
 * every node lands on the same circle and the labels overlap into a smear.
 */

// Same palette WeKnora uses, so the two views of the same wiki read alike.
const tone: Record<string, string> = {
  summary: '#2f6bdd',
  entity: '#2fa06a',
  concept: '#e08a2f',
  aggregate: '#6aa8e8',
  comparison: '#d9534f',
};
const fallbackTone = '#6b7280';

const types = ['summary', 'entity', 'concept', 'aggregate', 'comparison'];
export const wikiTypeLabel = (type: string) => `com_knowledge.wiki.${types.includes(type) ? type : 'page'}`;

const radiusOf = (node: LaidOutNode) => (node.degree >= 6 ? 6.5 : node.degree >= 3 ? 5 : 4);
const shorten = (title: string) => ([...title].length > 14 ? `${[...title].slice(0, 14).join('')}…` : title);

interface Props {
  graph: WikiGraph;
  selected: string;
  query?: string;
  onSelect: (slug: string) => void;
  /** Ask the provider for this page's neighbourhood; the parent merges it in. */
  onExpand?: (slug: string) => void;
  /** Slug currently being expanded, so its ring can show progress. */
  expanding?: string;
  /** Total pages in the whole wiki, when the backend reported one. */
  total?: number;
  /** True when the canvas shows only a slice of the wiki. */
  truncated?: boolean;
}

type View = { k: number; x: number; y: number };

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 3;

export function ProviderWikiGraph({ graph, selected, query = '', onSelect, onExpand, expanding, total, truncated }: Props) {
  const localize = useLocalize();
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [view, setView] = useState<View>({ k: 1, x: 0, y: 0 });
  const [hideIsolated, setHideIsolated] = useState(false);
  const [showArrows, setShowArrows] = useState(true);
  const [fullscreen, setFullscreen] = useState(false);
  const drag = useRef<{ startX: number; startY: number; origin: View; moved: boolean } | null>(null);
  const justDragged = useRef(false);

  const layout = useMemo(() => layoutWikiGraph(graph.nodes, graph.edges), [graph]);
  const nodesBySlug = useMemo(() => new Map(graph.nodes.map(node => [node.slug, node])), [graph.nodes]);
  const markerId = `wiki-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;

  useLayoutEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const observer = new ResizeObserver(entries => {
      const entry = entries[0];
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setSize({ width: Math.max(1, Math.round(width)), height: Math.max(1, Math.round(height)) });
    });
    observer.observe(stage);
    return () => observer.disconnect();
  }, []);

  // Fit leaves room for the legend panel on the right; without it the outermost
  // pages of the rightmost cluster end up underneath the panel.
  const LEGEND_WIDTH = 210;

  /** Fit the whole picture into the stage with a margin, centred. */
  const fit = useCallback(() => {
    if (!size.width || !size.height) return;
    const { minX, maxX, minY, maxY } = layout.bounds;
    // Hulls and captions stick out past the node centres; pad generously so a
    // fitted view does not clip the outermost labels.
    const availableWidth = Math.max(160, size.width - LEGEND_WIDTH);
    const padding = 40;
    const width = Math.max(1, maxX - minX) + padding * 2;
    const height = Math.max(1, maxY - minY) + padding * 2;
    const k = Math.min(availableWidth / width, size.height / height, 1.4);
    setView({
      k,
      x: LEGEND_WIDTH + availableWidth / 2 - ((minX + maxX) / 2) * k,
      y: size.height / 2 - ((minY + maxY) / 2) * k,
    });
  }, [layout, size]);

  // Refit when the data or the stage changes, but never while the user is
  // dragging: that would yank the picture out from under the cursor.
  useEffect(() => {
    if (drag.current) return;
    fit();
  }, [fit]);

  const zoomAt = useCallback((factor: number, clientX: number, clientY: number) => {
    setView(current => {
      const next = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, current.k * factor));
      const stage = stageRef.current;
      if (!stage) return current;
      const rect = stage.getBoundingClientRect();
      const px = clientX - rect.left;
      const py = clientY - rect.top;
      // Keep the point under the cursor fixed while the scale changes.
      return {
        k: next,
        x: px - ((px - current.x) * next) / current.k,
        y: py - ((py - current.y) * next) / current.k,
      };
    });
  }, []);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    // Non-passive so `preventDefault` can stop the page from scrolling behind
    // the stage. React's onWheel is passive, hence a native listener.
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      zoomAt(event.deltaY < 0 ? 1.12 : 1 / 1.12, event.clientX, event.clientY);
    };
    stage.addEventListener('wheel', onWheel, { passive: false });
    return () => stage.removeEventListener('wheel', onWheel);
  }, [zoomAt]);

  // Fullscreen is a fixed overlay with no visible close affordance on the
  // stage itself, so Escape has to work.
  useEffect(() => {
    if (!fullscreen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFullscreen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [fullscreen]);

  const needle = query.trim().toLowerCase();
  const matches = (title: string) => !needle || title.toLowerCase().includes(needle);
  const visible = hideIsolated ? layout.nodes.filter(node => !node.isolated) : layout.nodes;
  const visibleSlugs = new Set(visible.map(node => node.slug));

  const beginDrag = (event: React.PointerEvent) => {
    if (event.button !== 0) return;
    justDragged.current = false;
    drag.current = { startX: event.clientX, startY: event.clientY, origin: view, moved: false };
  };

  const moveDrag = (event: React.PointerEvent) => {
    const state = drag.current;
    if (!state) return;
    const dx = event.clientX - state.startX;
    const dy = event.clientY - state.startY;
    // A few pixels of jitter during a click must not count as a pan, or every
    // slightly imprecise click on a dot would scroll the graph instead of
    // selecting the page.
    if (Math.abs(dx) > 3 || Math.abs(dy) > 3) state.moved = true;
    if (!state.moved) return;
    setView({ k: state.origin.k, x: state.origin.x + dx, y: state.origin.y + dy });
  };

  const endDrag = () => {
    if (!drag.current) return;
    // The click event fires after pointerup, so the "did this move" answer has
    // to outlive the drag state itself.
    justDragged.current = drag.current.moved;
    drag.current = null;
  };

  /** Clicks still fire after a pan; swallow the one that follows a real drag. */
  const selectNode = (slug: string) => {
    if (justDragged.current) return;
    onSelect(slug);
  };

  const selectedNode = layout.bySlug.get(selected);

  return (
    <div
      className={
        fullscreen
          ? 'fixed inset-0 z-50 flex flex-col bg-white'
          : // Explicit height: the stage sizes its SVG from a ResizeObserver, so a
            // height-less wrapper would collapse it to zero.
            'flex h-[540px] min-h-0 flex-col overflow-hidden rounded-xl border border-border-base bg-[#fafbfe]'
      }
    >
      <div className="relative min-h-0 flex-1">
        <div ref={stageRef} className="h-full w-full" onPointerDown={event => beginDrag(event)}
          onPointerMove={moveDrag} onPointerUp={endDrag} onPointerCancel={endDrag}>
          {size.width > 0 && (
            <svg
              width={size.width}
              height={size.height}
              className="block cursor-grab touch-none select-none active:cursor-grabbing"
              role="group"
              aria-label={localize('com_knowledge.wiki.graph')}
            >
              <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
                <defs>
                  <marker
                    id={markerId}
                    viewBox="0 0 10 10"
                    refX="9"
                    refY="5"
                    markerWidth="6"
                    markerHeight="6"
                    orient="auto-start-reverse"
                  >
                    <path d="M 0 0 L 10 5 L 0 10 z" fill="#c3cad8" />
                  </marker>
                </defs>
                {/* Hulls first: they are the cluster's background, not an overlay. */}
                {layout.clusters.map(cluster =>
                  cluster.hull.length ? (
                    <polygon
                      key={`hull-${cluster.type}`}
                      points={cluster.hull.map(point => `${point.x},${point.y}`).join(' ')}
                      fill={tone[cluster.type] ?? fallbackTone}
                      fillOpacity={0.05}
                      stroke={tone[cluster.type] ?? fallbackTone}
                      strokeOpacity={0.18}
                      strokeWidth={1.2}
                      className="pointer-events-none"
                    />
                  ) : null,
                )}
                {graph.edges.map((edge, index) => {
                  const a = layout.bySlug.get(edge.source);
                  const b = layout.bySlug.get(edge.target);
                  if (!a || !b) return null;
                  if (!visibleSlugs.has(a.slug) || !visibleSlugs.has(b.slug)) return null;
                  const active = selected === a.slug || selected === b.slug;
                  const dim = !matches(a.title) && !matches(b.title);
                  return (
                    <line
                      key={`edge-${index}`}
                      x1={a.x}
                      y1={a.y}
                      x2={b.x}
                      y2={b.y}
                      stroke={active ? '#2f6bdd' : '#c3cad8'}
                      strokeWidth={active ? 1.6 : 0.9}
                      opacity={dim ? 0.12 : active ? 0.9 : 0.55}
                      markerEnd={showArrows ? `url(#${markerId})` : undefined}
                      className="pointer-events-none"
                    />
                  );
                })}
                {visible.map(node => {
                  const isSelected = selected === node.slug;
                  const visibleByFilter = matches(node.title);
                  const expandable = !!onExpand && canExpand(nodesBySlug.get(node.slug), node.degree);
                  const isExpanding = expanding === node.slug;
                  return (
                    <g
                      key={node.slug}
                      transform={`translate(${node.x} ${node.y})`}
                      tabIndex={0}
                      role="button"
                      aria-label={node.title}
                      aria-pressed={isSelected}
                      aria-busy={isExpanding || undefined}
                      opacity={visibleByFilter ? 1 : 0.18}
                      className="cursor-pointer outline-none"
                      onClick={() => selectNode(node.slug)}
                      onDoubleClick={() => { if (onExpand) onExpand(node.slug); }}
                      onKeyDown={event => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          onSelect(node.slug);
                        }
                      }}
                    >
                      {/* A hit target wider than the dot: 4px is hard to click. */}
                      <circle r={Math.max(11, radiusOf(node))} fill="transparent" />
                      {expandable && (
                        <circle
                          r={radiusOf(node) + 4}
                          fill="none"
                          stroke={tone[node.page_type] ?? fallbackTone}
                          strokeOpacity={isExpanding ? 0.95 : 0.4}
                          strokeWidth={1.2}
                          strokeDasharray="3 3"
                          className="pointer-events-none"
                        />
                      )}
                      {isSelected && (
                        <circle r={radiusOf(node) + 6} fill={tone[node.page_type] ?? fallbackTone} fillOpacity={0.22} />
                      )}
                      <circle
                        r={radiusOf(node)}
                        fill={tone[node.page_type] ?? fallbackTone}
                        stroke="#fff"
                        strokeWidth={1.4}
                        className="focus-visible:stroke-blue-500"
                      />
                      {node.labelled && (
                        <text
                          y={-(radiusOf(node) + 8)}
                          textAnchor="middle"
                          fontSize={12}
                          fontWeight={600}
                          fill={isSelected ? '#165dff' : '#414a5b'}
                          className="pointer-events-none select-none"
                        >
                          {shorten(node.title)}
                        </text>
                      )}
                    </g>
                  );
                })}
              </g>
            </svg>
          )}
        </div>

        {/* Legend, top-right, as WeKnora places it. */}
        <div className="pointer-events-auto absolute right-3 top-3 w-[186px] rounded-lg border border-border-base bg-white/95 p-3 text-caption shadow-sm backdrop-blur">
          <div className="mb-2 text-[12px] font-medium text-text-2">
            {localize('com_knowledge.wiki.graph_legend')}
          </div>
          <ul className="space-y-1.5">
            {layout.types.map(type => (
              <li key={type} className="flex items-center gap-2 text-text-2">
                <i className="inline-block size-2 shrink-0 rounded-full" style={{ background: tone[type] ?? fallbackTone }} />
                <span className="truncate">{localize(wikiTypeLabel(type))}</span>
                <span className="ml-auto shrink-0 text-text-3">
                  {layout.clusters.find(cluster => cluster.type === type)?.count ?? 0}
                </span>
              </li>
            ))}
          </ul>
          <div className="mt-3 space-y-1 border-t border-border-base pt-2">
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-text-2 hover:bg-fill-1 disabled:opacity-40"
              onClick={() => setHideIsolated(value => !value)}
              disabled={!layout.isolatedCount}
            >
              <span className={hideIsolated ? 'text-primary' : 'text-text-3'}>
                {hideIsolated ? '☑' : '☐'}
              </span>
              {localize('com_knowledge.wiki.graph_hide_isolated', { count: layout.isolatedCount })}
            </button>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-text-2 hover:bg-fill-1"
              onClick={() => setShowArrows(value => !value)}
            >
              <span className={showArrows ? 'text-primary' : 'text-text-3'}>{showArrows ? '☑' : '☐'}</span>
              {localize('com_knowledge.wiki.graph_show_arrows')}
            </button>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-text-2 hover:bg-fill-1"
              onClick={fit}
            >
              <span className="text-text-3">⊙</span>
              {localize('com_knowledge.wiki.graph_fit')}
            </button>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-1 py-1 text-left text-text-2 hover:bg-fill-1"
              onClick={() => setFullscreen(value => !value)}
            >
              <span className="text-text-3">{fullscreen ? '⤢' : '⛶'}</span>
              {localize(fullscreen ? 'com_knowledge.wiki.graph_exit_fullscreen' : 'com_knowledge.wiki.graph_fullscreen')}
            </button>
          </div>
          <div className="mt-2 border-t border-border-base pt-2 text-text-3">
            {localize('com_knowledge.wiki.graph_node_count', {
              shown: visible.length,
              total: total ?? layout.nodes.length,
            })}
          </div>
          {truncated && onExpand && (
            <div className="mt-1 text-text-3">{localize('com_knowledge.wiki.graph_expand_hint')}</div>
          )}
          {selectedNode && (
            <div className="mt-1 truncate text-text-3" title={selectedNode.title}>
              {selectedNode.title}
            </div>
          )}
        </div>

        {/* Movement hint, bottom-left: the stage has no scrollbars to imply it. */}
        <div className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-text-3">
          {localize('com_knowledge.wiki.graph_hint')}
        </div>
      </div>
    </div>
  );
}
